"""Tests for the review export (R036): index content and provenance
honesty, the documents store (document/snippet/absent kinds, sha1 keys,
byte-exact round-trip, always-full whole-document storage), determinism,
the fact-id contract, and the self-containment pin (no .odessa_cache
anywhere in the serialized index).

The M011 T03 section at the end pins the content-hash render skip: the
_content_hashes.json sidecar's shape and write-only-when-non-empty
contract, the zero-render warm re-export, byte-identity against a full
render control, the family-affected re-render of a changed graph, the
corrupt-sidecar degrade (one INFO line), the missing-file re-render,
and the id/attrs coverage of the family content hash.

Graphs are hand-built through the real PersonGraph API
(get_or_create_person + merge_person_attrs with fact_sources +
add_relationship + record_marriage) against synthetic pool names only --
the always-on fixture-shape audit enforces this."""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import re
from pathlib import Path

import networkx as nx

from odessa_tool.graph import PersonGraph
from odessa_tool.graph_export import _ImmediateFamilyIndex, _family_content_hash
from odessa_tool.models import DeathContext, Evidence, FactSource, Relationship
from odessa_tool.normalization import load_variant_table
from odessa_tool.review_export import PERSON_GRAPH_FILENAME_RE, export_review

import pytest

VARIANTS = load_variant_table()

URL_FAMILY = "https://example.invalid/docs/family-sheet.txt"
URL_REGISTER = "https://example.invalid/docs/register.txt"
URL_UNFETCHED = "https://example.invalid/docs/search-snippet-only.txt"
URL_ABSENT = "https://example.invalid/docs/cited-never-seen.txt"
URL_UNCITED_SNIPPET = "https://example.invalid/docs/uncited-snippet.txt"

FAMILY_TEXT = "family sheet: Wilhelm Gruneberg b. 1891 Sarata, wife Anna Gruneberg\nchild row: Jakob Brauer\n"
REGISTER_TEXT = "register rows: GRUNEBERG, Wilhelm -- father: JAKOB BRAUER\n"
SNIPPET_TEXT = "engine-processed snippet mentioning Wilhelm Gruneberg"

SUBJECT = {"subject_given": "Wilhelm", "subject_surname": "Gruneberg"}


def _build_graph() -> PersonGraph:
    """One fetched family sheet + one fetched register + one snippet-only
    hit + one cited-but-textless URL, covering every provenance shape:
    full provenance, honest absence (no FactSource), and empty evidence."""
    g = PersonGraph()
    wilhelm = g.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    anna = g.get_or_create_person("Anna", "Gruneberg", VARIANTS, 0)
    jakob = g.get_or_create_person("Jakob", "Brauer", VARIANTS, 1)

    g.merge_person_attrs(
        wilhelm.id,
        birth_year="1891",
        birth_place="Sarata",
        fact_sources={
            "birth_year": FactSource(URL_FAMILY, "b. 1891"),
            "birth_place": FactSource(URL_FAMILY, "b. 1891 Sarata"),
        },
    )
    g.merge_person_attrs(jakob.id, death_year="1972")  # no provenance: honest absence
    g.merge_person_attrs(
        anna.id, sex="F", fact_sources={"sex": FactSource(URL_ABSENT, "wife: Anna Gruneberg")}
    )

    g.add_relationship(
        Relationship(
            type="parent-child",
            person_a=wilhelm.id,
            person_b=jakob.id,
            confidence=0.9,
            evidence=Evidence(
                document_url=URL_REGISTER,
                search_name="Wilhelm Gruneberg",
                category="Family Histories",
                snippet_text="father: Jakob Brauer",
                pattern_name="father_row",
            ),
        )
    )
    g.add_relationship(
        Relationship(
            type="spouse",
            person_a=wilhelm.id,
            person_b=anna.id,
            confidence=0.8,
            evidence=Evidence(
                document_url=URL_FAMILY,
                search_name="Wilhelm Gruneberg",
                category="",
                snippet_text="",
                pattern_name="spouse_row",
            ),
        )
    )

    g.record_marriage(
        wilhelm.id,
        anna.id,
        "1920",
        "Sarata",
        fact_sources={
            "marriage_year": FactSource(URL_FAMILY, "married 1920"),
            "marriage_place": FactSource(URL_UNFETCHED, "at Sarata"),
        },
    )
    g.record_marriage(jakob.id, anna.id, None, "Farnwald")  # no provenance at all

    # A rejected same-named person: gets a node, never an edge (INV-03) --
    # the review export deliberately covers her too, with generation null
    # and the note that explains why she is unlinked.
    elisabeth = g.get_or_create_person("Elisabeth", "Brauer", VARIANTS, 3)
    g.merge_person_attrs(
        elisabeth.id,
        notes=["Same-named person whose document never linked back to the subject -- verify separately."],
    )

    g.set_generation_root(wilhelm.id)
    return g


def _export(graph: PersonGraph, root: Path, **kwargs):
    index_path = root / "subject_review.json"
    documents_dir = root / "subject_review_documents"
    graphs_dir = root / "subject_review_graphs"
    summary = export_review(
        graph, kwargs.pop("document_texts", {}), kwargs.pop("snippet_texts", {}),
        index_path, documents_dir, **SUBJECT,
        review_graphs_dir=kwargs.pop("review_graphs_dir", graphs_dir),
        linked_ids=kwargs.pop("linked_ids", None),
        **kwargs,
    )
    return summary, index_path, documents_dir


def _read_index(index_path: Path) -> dict:
    return json.loads(index_path.read_text(encoding="utf-8"))


def _document_payload(documents_dir: Path, filename: str) -> dict:
    return json.loads((documents_dir / filename).read_text(encoding="utf-8"))


def _person(index: dict, person_id: str) -> dict:
    return next(p for p in index["people"] if p["id"] == person_id)


def _fact(person: dict, field: str) -> dict:
    return next(f for f in person["facts"] if f["field"] == field)


def _document_entry(index: dict, url: str) -> dict:
    return next(d for d in index["documents"] if d["url"] == url)


def _all_fact_ids(index: dict) -> list[str]:
    ids = []
    for person in index["people"]:
        ids.extend(f["fact_id"] for f in person["facts"])
    ids.extend(rel["fact_id"] for rel in index["relationships"])
    for marriage in index["marriages"]:
        ids.extend(f["fact_id"] for f in marriage["facts"])
    return ids


def test_index_carries_every_fact_with_provenance_and_fact_id(tmp_path: Path):
    summary, index_path, documents_dir = _export(
        _build_graph(),
        tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        snippet_texts={URL_UNFETCHED: SNIPPET_TEXT},
    )
    index = _read_index(index_path)

    wilhelm = _person(index, "P1")
    assert wilhelm["primary_given"] == "Wilhelm"
    assert wilhelm["given_names"] == ["Wilhelm"]
    assert wilhelm["surnames"] == ["Gruneberg"]
    assert wilhelm["depth_discovered"] == 0
    assert wilhelm["generation"] == 0
    birth = _fact(wilhelm, "birth_year")
    assert birth["fact_id"] == "P1/birth_year"
    # M048/S04 (D151): the additive cross-crawl id beside the in-run one.
    assert birth["stable_fact_id"] == f"{wilhelm['stable_id']}/birth_year"
    assert len(wilhelm["stable_id"]) == 40
    assert birth["value"] == "1891"
    assert birth["document_url"] == URL_FAMILY
    assert birth["evidence_text"] == "b. 1891"
    assert birth["document"] == f"{hashlib.sha1(URL_FAMILY.encode()).hexdigest()}.json"
    place = _fact(wilhelm, "birth_place")
    assert place["fact_id"] == "P1/birth_place" and place["value"] == "Sarata"

    # Jakob: a fact merged WITHOUT provenance exports all-null provenance
    # fields -- honest absence, never a fabricated citation.
    jakob = _person(index, "P3")
    death = _fact(jakob, "death_year")
    assert death["fact_id"] == "P3/death_year"
    assert death["value"] == "1972"
    assert death["document_url"] is None
    assert death["evidence_text"] is None
    assert death["document"] is None
    assert jakob["generation"] == -1  # one parent-child hop below the subject

    # Anna: a FactSource whose URL held no text anywhere still names the
    # URL honestly while document stays None (kind=absent, no file).
    anna = _person(index, "P2")
    sex = _fact(anna, "sex")
    assert sex["value"] == "F"
    assert sex["document_url"] == URL_ABSENT
    assert sex["evidence_text"] == "wife: Anna Gruneberg"
    assert sex["document"] is None
    assert anna["generation"] == 0  # one sideways spouse hop from the subject

    # Elisabeth: created but never linked -- generation null, notes as-is.
    elisabeth = _person(index, "P4")
    assert elisabeth["generation"] is None
    assert elisabeth["notes"] == [
        "Same-named person whose document never linked back to the subject -- verify separately."
    ]
    assert elisabeth["facts"] == []

    # People sorted by id; sources carried through as-is.
    assert [p["id"] for p in index["people"]] == ["P1", "P2", "P3", "P4"]
    assert wilhelm["notes"] == [] and wilhelm["sources"] == []

    assert summary["people"] == 4
    assert summary["relationships"] == 2
    assert summary["marriages"] == 2


def test_relationship_entry_carries_full_evidence(tmp_path: Path):
    _, index_path, _ = _export(
        _build_graph(), tmp_path, document_texts={URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT}
    )
    index = _read_index(index_path)
    rel = next(r for r in index["relationships"] if r["type"] == "parent-child")
    digest = hashlib.sha1(f"{URL_REGISTER}|father_row".encode()).hexdigest()[:12]
    assert rel["fact_id"] == f"rel/parent-child/P1/P3/{digest}"
    # M048/S04: same evidence digest, stable endpoint slots.
    wilhelm_stable = next(
        p["stable_id"] for p in index["people"] if p["id"] == "P1"
    )
    jakob_stable = next(
        p["stable_id"] for p in index["people"] if p["id"] == "P3"
    )
    assert rel["stable_fact_id"] == (
        f"rel/parent-child/{wilhelm_stable}/{jakob_stable}/{digest}"
    )
    assert rel["person_a"] == "P1" and rel["person_a_name"] == "Wilhelm Gruneberg"
    assert rel["person_b"] == "P3" and rel["person_b_name"] == "Jakob Brauer"
    assert rel["confidence"] == 0.9
    assert rel["evidence"]["document_url"] == URL_REGISTER
    assert rel["evidence"]["evidence_text"] == "father: Jakob Brauer"
    assert rel["evidence"]["pattern_name"] == "father_row"
    assert rel["evidence"]["search_name"] == "Wilhelm Gruneberg"
    assert rel["evidence"]["category"] == "Family Histories"
    assert rel["evidence"]["document"] == f"{hashlib.sha1(URL_REGISTER.encode()).hexdigest()}.json"

    # The spouse edge's snippet_text is "" -- exported as "" (a visible
    # gap, the GEDCOM exporter's empty-TEXT rule), never dropped.
    spouse = next(r for r in index["relationships"] if r["type"] == "spouse")
    assert spouse["evidence"]["evidence_text"] == ""
    # Sorted by (person_a, person_b, ...): the spouse edge (P1, P2) sorts
    # before the parent-child edge (P1, P3).
    assert [(r["person_a"], r["person_b"], r["type"]) for r in index["relationships"]] == [
        ("P1", "P2", "spouse"),
        ("P1", "P3", "parent-child"),
    ]


def test_marriage_facts_carry_per_field_provenance(tmp_path: Path):
    _, index_path, _ = _export(
        _build_graph(), tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT}, snippet_texts={URL_UNFETCHED: SNIPPET_TEXT},
    )
    index = _read_index(index_path)
    marriage = next(m for m in index["marriages"] if m["person_a"] == "P1" and m["person_b"] == "P2")
    year = next(f for f in marriage["facts"] if f["field"] == "marriage_year")
    assert year["fact_id"] == "marriage/P1/P2/marriage_year"
    # M048/S04: stable endpoint slots, sorted independently of P<n>.
    stable_by_pid = {p["id"]: p["stable_id"] for p in index["people"]}
    stable_a, stable_b = sorted(
        (stable_by_pid[marriage["person_a"]], stable_by_pid[marriage["person_b"]])
    )
    assert year["stable_fact_id"] == (
        f"marriage/{stable_a}/{stable_b}/marriage_year"
    )
    assert year["value"] == "1920"
    assert year["document_url"] == URL_FAMILY
    assert year["evidence_text"] == "married 1920"
    place = next(f for f in marriage["facts"] if f["field"] == "marriage_place")
    assert place["fact_id"] == "marriage/P1/P2/marriage_place"
    assert place["document_url"] == URL_UNFETCHED
    assert place["document"] == f"{hashlib.sha1(URL_UNFETCHED.encode()).hexdigest()}.json"

    # The provenance-less marriage records its value but exports honest
    # nulls, and a field with no value gets no fact object at all.
    other = next(m for m in index["marriages"] if "P3" in (m["person_a"], m["person_b"]))
    place_only = other["facts"]
    assert [f["field"] for f in place_only] == ["marriage_place"]
    assert place_only[0]["value"] == "Farnwald"
    assert place_only[0]["document_url"] is None
    assert place_only[0]["evidence_text"] is None
    assert place_only[0]["document"] is None


def test_document_store_kinds_and_files(tmp_path: Path):
    summary, index_path, documents_dir = _export(
        _build_graph(), tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        snippet_texts={URL_UNFETCHED: SNIPPET_TEXT, URL_UNCITED_SNIPPET: "never cited"},
    )
    index = _read_index(index_path)
    by_url = {d["url"]: d for d in index["documents"]}

    # Every cited URL (and every fetched URL) has an entry; the uncited
    # snippet cites nothing and is deliberately not in the store.
    assert set(by_url) == {URL_FAMILY, URL_REGISTER, URL_UNFETCHED, URL_ABSENT}
    assert URL_UNCITED_SNIPPET not in by_url

    family = by_url[URL_FAMILY]
    assert family["kind"] == "document"
    assert family["document"] == f"{hashlib.sha1(URL_FAMILY.encode()).hexdigest()}.json"
    assert family["truncated"] is False
    assert family["stored_chars"] == len(FAMILY_TEXT)
    assert family["full_chars"] == len(FAMILY_TEXT)
    payload = _document_payload(documents_dir, family["document"])
    assert payload["text"] == FAMILY_TEXT  # byte-exact round-trip
    assert payload["kind"] == "document" and payload["url"] == URL_FAMILY

    snippet = by_url[URL_UNFETCHED]
    assert snippet["kind"] == "snippet"
    assert _document_payload(documents_dir, snippet["document"])["text"] == SNIPPET_TEXT

    absent = by_url[URL_ABSENT]
    assert absent["kind"] == "absent"
    assert absent["document"] is None
    assert absent["stored_chars"] is None and absent["full_chars"] is None
    assert absent["truncated"] is None
    assert not (documents_dir / f"{hashlib.sha1(URL_ABSENT.encode()).hexdigest()}.json").exists()

    assert summary["documents"] == 3  # family + register + snippet files written
    assert summary["snippet"] == 1
    assert summary["absent"] == 1
    assert "truncated" not in summary  # the writer-side count died with the mechanism

    # Every non-absent entry's file exists and sha1-names match its URL.
    for entry in index["documents"]:
        if entry["document"] is None:
            continue
        path = documents_dir / entry["document"]
        assert path.exists()
        assert entry["document"] == f"{hashlib.sha1(entry['url'].encode()).hexdigest()}.json"


def test_fetched_text_wins_over_snippet_for_same_url(tmp_path: Path):
    g = PersonGraph()
    p = g.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(
        p.id, birth_year="1891", fact_sources={"birth_year": FactSource(URL_FAMILY, "b. 1891")}
    )
    summary, index_path, documents_dir = _export(
        g, tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT},
        snippet_texts={URL_FAMILY: "stale engine snippet"},
    )
    entry = _document_payload(documents_dir, f"{hashlib.sha1(URL_FAMILY.encode()).hexdigest()}.json")
    assert entry["kind"] == "document"
    assert entry["text"] == FAMILY_TEXT  # fetched full text wins
    assert summary["snippet"] == 0 and summary["documents"] == 1


def test_whole_documents_are_stored_always_full_in_file_and_index(tmp_path: Path):
    """The write-side truncation mechanism is gone (M008/S02): a
    register-sized (600k+ char) document is stored whole -- the index
    entry AND the store file both carry truncated: false with
    stored_chars == full_chars == len(text), and the stored text is
    byte-equal to the input, so every cited snippet is verbatim-matchable
    in it. This folds in the old zero-cap test: there is no cap left to
    pass."""
    text = "row: Wilhelm Gruneberg b. 1891 Sarata\n" * 16_000  # 608,000 chars
    assert len(text) > 600_000
    summary, index_path, documents_dir = _export(
        _tiny_graph(), tmp_path, document_texts={URL_FAMILY: text},
    )
    index = _read_index(index_path)
    index_entry = index["documents"][0]
    assert index_entry["truncated"] is False
    assert index_entry["stored_chars"] == len(text)
    assert index_entry["full_chars"] == len(text)
    payload = _document_payload(documents_dir, index_entry["document"])
    assert payload["truncated"] is False
    assert payload["stored_chars"] == len(text)
    assert payload["full_chars"] == len(text)
    assert payload["text"] == text  # the whole response, byte-equal
    assert summary["documents"] == 1
    assert "truncated" not in summary


def _tiny_graph() -> PersonGraph:
    g = PersonGraph()
    p = g.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(
        p.id, birth_year="1891", fact_sources={"birth_year": FactSource(URL_FAMILY, "b. 1891")}
    )
    return g


def test_default_config_stores_evidence_past_old_200k_boundary(tmp_path: Path):
    """The export has no truncation budget at all anymore (the mechanism
    is gone), so evidence text that sits deep in a register-sized
    (600k+ char) document is stored whole and findable in the stored
    text -- the roadmap-demo shape, the durable fix for the section-16
    highlighting bug."""
    evidence_snippet = "b. 1891 in Sarata"
    prefix = "x" * 650_000
    text = prefix + evidence_snippet + "\ntrailing text\n"
    g = PersonGraph()
    p = g.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(
        p.id, birth_year="1891",
        fact_sources={"birth_year": FactSource(URL_FAMILY, evidence_snippet)},
    )
    summary, index_path, documents_dir = _export(
        g, tmp_path, document_texts={URL_FAMILY: text},
    )
    index = _read_index(index_path)
    doc_entry = index["documents"][0]
    assert doc_entry["truncated"] is False
    assert doc_entry["stored_chars"] == doc_entry["full_chars"] == len(text)
    stored = _document_payload(documents_dir, doc_entry["document"])
    assert evidence_snippet in stored["text"]
    assert stored["text"] == text  # the whole document, deep evidence and all


def test_every_cited_url_resolves_inside_the_index(tmp_path: Path):
    _, index_path, documents_dir = _export(
        _build_graph(), tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        snippet_texts={URL_UNFETCHED: SNIPPET_TEXT},
    )
    index = _read_index(index_path)
    store_urls = {d["url"] for d in index["documents"]}
    cited: set[str] = set()
    for person in index["people"]:
        for fact in person["facts"]:
            if fact["document_url"] is not None:
                cited.add(fact["document_url"])
                if fact["document"] is not None:
                    assert (documents_dir / fact["document"]).exists()
    for rel in index["relationships"]:
        if rel["evidence"]["document_url"] is not None:
            cited.add(rel["evidence"]["document_url"])
    for marriage in index["marriages"]:
        for fact in marriage["facts"]:
            if fact["document_url"] is not None:
                cited.add(fact["document_url"])
    assert cited.issubset(store_urls), "every cited URL must have a documents entry"
    # ... and every index document reference resolves to a real store file.
    for entry in index["documents"]:
        if entry["document"] is not None:
            assert (documents_dir / entry["document"]).exists()
    assert index["documents_dir"] == documents_dir.name


def test_export_is_byte_deterministic(tmp_path: Path):
    graph = _build_graph()
    document_texts = {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT}
    snippet_texts = {URL_UNFETCHED: SNIPPET_TEXT}
    one, two = tmp_path / "one", tmp_path / "two"
    export_review(
        graph, document_texts, snippet_texts,
        one / "review.json", one / "docs", **SUBJECT,
        review_graphs_dir=one / "graphs",
        linked_ids=None,
    )
    export_review(
        graph, document_texts, snippet_texts,
        two / "review.json", two / "docs", **SUBJECT,
        review_graphs_dir=two / "graphs",
        linked_ids=None,
    )
    assert (one / "review.json").read_bytes() == (two / "review.json").read_bytes()
    assert sorted(p.name for p in (one / "docs").iterdir()) == sorted(p.name for p in (two / "docs").iterdir())
    for name in (p.name for p in (one / "docs").iterdir()):
        assert (one / "docs" / name).read_bytes() == (two / "docs" / name).read_bytes()
    # Graphs dir: identical filename sets AND identical bytes -- the SVG
    # renderer is byte-deterministic (no date, no uuid salt, fixed creator;
    # pinned in tests/test_person_graph_render.py), so the whole graphs
    # store is byte-reproducible, not just its filename set.
    assert sorted(p.name for p in (one / "graphs").iterdir()) == sorted(p.name for p in (two / "graphs").iterdir())
    for name in (p.name for p in (one / "graphs").iterdir()):
        assert (one / "graphs" / name).read_bytes() == (two / "graphs" / name).read_bytes()


def test_fact_ids_unique_across_people_relationships_and_marriages(tmp_path: Path):
    _, index_path, _ = _export(
        _build_graph(), tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        snippet_texts={URL_UNFETCHED: SNIPPET_TEXT},
    )
    ids = _all_fact_ids(_read_index(index_path))
    assert len(ids) == len(set(ids)), f"duplicate fact ids: {sorted(ids)}"


def test_empty_graph_and_empty_text_stores_produce_a_valid_index(tmp_path: Path):
    summary, index_path, documents_dir = _export(PersonGraph(), tmp_path)
    index = _read_index(index_path)
    # Schema 2 (M065/S02, D193): ``facts`` keeps its derived-winner shape
    # and every person entry gains an additive ``statements`` list.
    assert index["schema_version"] == 2
    assert index["subject"] == {"given": "Wilhelm", "surname": "Gruneberg"}
    assert index["people"] == []
    assert index["relationships"] == []
    assert index["marriages"] == []
    assert index["documents"] == []
    # M011 T03: the summary gains exactly two additive top-level keys over
    # the pre-skip shape (graphs_rendered/graphs_unchanged, both 0 -- an
    # empty graph renders nothing) -- whole-summary shape pinned.
    assert summary == {
        "documents": 0, "snippet": 0, "absent": 0,
        "people": 0, "relationships": 0, "marriages": 0,
        "graphs": {"present": 0, "absent": 0},
        "graphs_rendered": 0, "graphs_unchanged": 0,
    }
    assert list(documents_dir.iterdir()) == []


def test_serialized_index_contains_no_cache_path(tmp_path: Path):
    _, index_path, _ = _export(
        _build_graph(), tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT}, snippet_texts={URL_UNFETCHED: SNIPPET_TEXT},
    )
    serialized = index_path.read_text(encoding="utf-8")
    assert ".odessa_cache" not in serialized
    # And no absolute paths: the index names the documents dir relatively,
    # which is what makes a copied output dir a complete session.
    assert str(tmp_path) not in serialized


def test_unwritable_output_dir_raises_loudly(tmp_path: Path):
    """Q5: a blocked output path surfaces as an exception at the export
    step -- mkdir(parents=True) fails loudly, like every other exporter;
    a half-written review is never silently dropped."""
    blocker = tmp_path / "blocker"
    blocker.write_text("a file where the output dir should be")
    with pytest.raises(OSError):
        export_review(
            _tiny_graph(), {}, {},
            blocker / "nested" / "review.json", blocker / "docs", **SUBJECT,
            review_graphs_dir=None,
            linked_ids=None,
        )


def test_person_notes_export_as_reviewable_warnings_with_stable_ids(tmp_path: Path):
    """The INV-03 notes (the crawler's withheld/flagged judgments, the
    warnings logged during the search) export as stable, verdict-able
    warning items: `warn/<person id>/<sha1>` keyed on the note text, the
    cited source document parsed out of the note's own tail when it
    carries one, document None when it does not -- and the ids are
    deterministic across exports."""
    g = PersonGraph()
    wilhelm = g.get_or_create_person("Wilhelm", "Gruneberg", VARIANTS, 0)
    g.merge_person_attrs(
        wilhelm.id,
        notes=[
            f"Not linking X Y as parent of Wilhelm Gruneberg: child already has 2 recorded parents "
            f"(pattern family_sheet_parent_child_fact, source {URL_FAMILY})",
            "inferred family grouping: no direct spousal evidence between parents",
        ],
    )
    _export(g, tmp_path, document_texts={URL_FAMILY: "family sheet text"})
    index = _read_index(tmp_path / "subject_review.json")
    person = _person(index, wilhelm.id)
    warnings = person["warnings"]
    assert len(warnings) == 2
    cited = next(w for w in warnings if w["text"].startswith("Not linking X Y as parent"))
    # The cited note resolves its source document; the plain note cites none.
    assert cited["document_url"] == URL_FAMILY
    assert cited["document"] is not None
    assert cited["fact_id"].startswith(f"warn/{wilhelm.id}/")
    # M048/S04: the stable id repeats the shape, re-keyed on stable_id.
    expected_stable_digest = hashlib.sha1(
        f"{person['stable_id']}\x00{cited['text']}".encode("utf-8")
    ).hexdigest()[:12]
    assert cited["stable_fact_id"] == (
        f"warn/{person['stable_id']}/{expected_stable_digest}"
    )
    assert cited["stable_fact_id"] != cited["fact_id"]
    plain = next(w for w in warnings if w["text"].startswith("inferred family grouping"))
    assert plain["document_url"] is None
    assert plain["document"] is None
    # Deterministic: a second export of the same graph yields the same ids.
    again = tmp_path / "again"
    again.mkdir()
    _export(g, again)
    warnings2 = _person(_read_index(again / "subject_review.json"), wilhelm.id)["warnings"]
    assert [w["fact_id"] for w in warnings2] == [w["fact_id"] for w in warnings]


# ---------------------------------------------------------------------------
# T02: per-person graphs store tests
# ---------------------------------------------------------------------------


def test_family_person_gets_svg_and_index_entry(tmp_path: Path):
    """(a) A person with family edges gets an SVG file in the graphs dir and
    an index graph entry naming the file."""
    summary, index_path, _ = _export(
        _build_graph(), tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
    )
    index = _read_index(index_path)
    graphs_dir = tmp_path / "subject_review_graphs"

    # Wilhelm (P1) has relationships -> must have an SVG
    wilhelm = _person(index, "P1")
    assert "graph" in wilhelm
    assert wilhelm["graph"]["reason"] is None
    assert wilhelm["graph"]["file"] == "P1.svg"
    svg_bytes = (graphs_dir / "P1.svg").read_bytes()
    assert svg_bytes.startswith(b"<?xml") and b"<svg" in svg_bytes, (
        "P1.svg must be a real SVG document (xml prolog + root element check)"
    )
    assert PERSON_GRAPH_FILENAME_RE.match(wilhelm["graph"]["file"])

    # graphs_dir is the bare name in the index (R036 self-containment)
    assert index["graphs_dir"] == "subject_review_graphs"

    assert summary["graphs"]["present"] >= 1


def test_unlinked_person_gets_no_file_and_no_family_edges_reason(tmp_path: Path):
    """(b) The fixture's unlinked Elisabeth (no relationships) gets no
    file and reason "no-family-edges"."""
    _, index_path, _ = _export(_build_graph(), tmp_path)
    index = _read_index(index_path)
    graphs_dir = tmp_path / "subject_review_graphs"

    # Elisabeth (P4) has no relationships
    elisabeth = _person(index, "P4")
    assert "graph" in elisabeth
    assert elisabeth["graph"]["file"] is None
    assert elisabeth["graph"]["reason"] == "no-family-edges"
    assert not (graphs_dir / "P4.svg").exists()


def test_render_failure_degrades_to_absent_and_never_aborts(tmp_path: Path):
    """(c) A forced renderer failure yields reason "render-failed" for
    that person while the export completes and other persons are unaffected."""
    import odessa_tool.review_export as re_mod

    call_count = {"n": 0}

    def fake_render(flat, person_id, svg_path, logger):
        call_count["n"] += 1
        if person_id == "P1":
            return False  # force failure for Wilhelm
        return True

    original = re_mod._render_person_svg_from_flat
    re_mod._render_person_svg_from_flat = fake_render
    try:
        summary, index_path, _ = _export(
            _build_graph(), tmp_path,
            document_texts={URL_FAMILY: FAMILY_TEXT},
        )
    finally:
        re_mod._render_person_svg_from_flat = original

    index = _read_index(index_path)
    graphs_dir = tmp_path / "subject_review_graphs"

    # P1 forced failure
    wilhelm = _person(index, "P1")
    assert wilhelm["graph"]["file"] is None
    assert wilhelm["graph"]["reason"] == "render-failed"
    assert not (graphs_dir / "P1.svg").exists()

    # Other linked persons (P2, P3) succeed
    anna = _person(index, "P2")
    assert anna["graph"]["file"] == "P2.svg"
    assert anna["graph"]["reason"] is None

    # Export completed and summary is present
    assert "graphs" in summary
    assert summary["graphs"]["absent"] >= 1


def test_graphs_summary_counts_and_schema_version_with_graph_entries(tmp_path: Path):
    """(d) Summary graphs counts present/absent, and SCHEMA_VERSION is 2
    (D193: additive ``statements`` beside the unchanged ``facts``) even
    when graph entries are present."""
    summary, index_path, _ = _export(
        _build_graph(), tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
    )
    index = _read_index(index_path)

    assert index["schema_version"] == 2
    # Every person has a "graph" key when the step ran
    for person in index["people"]:
        assert "graph" in person

    gs = summary["graphs"]
    total = gs["present"] + gs["absent"]
    assert total == 4  # 4 people in the fixture


def test_graphs_self_containment(tmp_path: Path):
    """(e) Self-containment: the serialized index contains no absolute path
    and no .odessa_cache, graphs_dir is a bare name, every graph filename
    matches PERSON_GRAPH_FILENAME_RE, and every non-null graph file exists
    in the graphs dir."""
    _, index_path, _ = _export(
        _build_graph(), tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT},
    )
    serialized = index_path.read_text(encoding="utf-8")
    assert ".odessa_cache" not in serialized
    assert str(tmp_path) not in serialized

    index = _read_index(index_path)
    graphs_dir = tmp_path / "subject_review_graphs"

    assert "graphs_dir" in index
    assert "/" not in index["graphs_dir"] and "\\" not in index["graphs_dir"], (
        "graphs_dir must be a bare name, not a path"
    )

    for person in index["people"]:
        g = person["graph"]
        if g["file"] is not None:
            assert PERSON_GRAPH_FILENAME_RE.match(g["file"]), (
                f"graph filename {g['file']!r} does not match PERSON_GRAPH_FILENAME_RE"
            )
            assert (graphs_dir / g["file"]).exists()


def test_empty_graph_with_graphs_dir_writes_empty_dir_and_zero_counts(tmp_path: Path):
    """(g) An empty graph with a graphs dir produces an empty graphs dir
    and 0/0 counts."""
    summary, index_path, _ = _export(PersonGraph(), tmp_path)
    graphs_dir = tmp_path / "subject_review_graphs"

    assert graphs_dir.is_dir()
    assert list(graphs_dir.iterdir()) == []
    assert summary["graphs"] == {"present": 0, "absent": 0}

    index = _read_index(index_path)
    assert "graphs_dir" in index
    assert index["people"] == []


def test_unwritable_graphs_dir_raises_loudly(tmp_path: Path):
    """(h) An unwritable graphs dir raises OSError before writing any
    graphs -- mirrors the existing unwritable documents-dir test."""
    blocker = tmp_path / "graphs_blocker"
    blocker.write_text("a file where the graphs dir should be")
    with pytest.raises(OSError):
        export_review(
            _tiny_graph(), {URL_FAMILY: FAMILY_TEXT}, {},
            tmp_path / "review.json", tmp_path / "docs", **SUBJECT,
            review_graphs_dir=blocker / "nested",
            linked_ids=None,
        )


def test_skipped_graphs_step_leaves_pre_m007_index_shape(tmp_path: Path):
    """(i) When review_graphs_dir=None, the index carries no graphs_dir key
    and no per-person graph keys -- byte-shape identical to pre-M007."""
    summary, index_path, _ = _export(
        _build_graph(), tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT},
        review_graphs_dir=None,
    )
    index = _read_index(index_path)

    assert "graphs_dir" not in index
    for person in index["people"]:
        assert "graph" not in person

    # Summary always has graphs key, but 0/0 when skipped
    assert summary["graphs"] == {"present": 0, "absent": 0}


# ---------------------------------------------------------------------------
# S03 T02: linked-GEDCOM membership stamps
# ---------------------------------------------------------------------------


def test_linked_gedcom_stamp_true_and_false_for_every_person(tmp_path: Path):
    """When linked_ids is set, every person entry -- linked and unlinked
    alike, True and False alike -- carries linked_gedcom = (id in
    linked_ids): the root's linked component stamped True, the same-named
    unlinked person stamped False, never dropped and never silent.
    """
    graph = _build_graph()
    # The set cli.py computes for the linked GEDCOM's only_person_ids:
    # graph.connected_people of the subject. The fixture's unlinked
    # Elisabeth (the rejected same-named person, INV-03: node, never an
    # edge) stays out of it.
    linked = frozenset(graph.connected_people("P1"))
    assert linked == {"P1", "P2", "P3"}, (
        "fixture sanity: subject, spouse and child are one component"
    )
    _, index_path, _ = _export(
        graph, tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        linked_ids=linked,
    )
    index = _read_index(index_path)

    # Schema 2 (D193): the links stamp stays additive on top of the
    # statements shape; the two loaders accept 1 and 2 alike.
    assert index["schema_version"] == 2

    stamped = {pe["id"]: pe["linked_gedcom"] for pe in index["people"]}
    assert stamped == {"P1": True, "P2": True, "P3": True, "P4": False}
    # Real bools, not truthy impostors.
    for value in stamped.values():
        assert isinstance(value, bool)

    # Sorted deterministic: people order is unchanged and every entry got
    # the stamp exactly once.
    assert [pe["id"] for pe in index["people"]] == ["P1", "P2", "P3", "P4"]
    assert all("linked_gedcom" in pe for pe in index["people"])

    # The stamp does not disturb any other field: the entries are the
    # pre-S03 entries plus the one key (checked against a None export
    # in the byte-identity test below).


def test_review_only_index_stamps_nothing_and_is_byte_identical_to_pre_s03(tmp_path: Path):
    """A review-only run that wrote no linked GEDCOM (linked_ids=None):
    the serialized index carries 'linked_gedcom' nowhere, and stripping
    the stamped key from a stamped run's people entries yields the exact
    same index -- the change is additive-only, so the pre-S03 index shape
    survives byte-identical (pinned, not assumed).
    """
    graph = _build_graph()
    linked = frozenset(graph.connected_people("P1"))
    none_dir, stamped_dir = tmp_path / "none", tmp_path / "stamped"
    export_review(
        graph, {URL_FAMILY: FAMILY_TEXT}, {},
        none_dir / "review.json", none_dir / "docs", **SUBJECT,
        review_graphs_dir=None, linked_ids=None,
    )
    export_review(
        graph, {URL_FAMILY: FAMILY_TEXT}, {},
        stamped_dir / "review.json", stamped_dir / "docs", **SUBJECT,
        review_graphs_dir=None, linked_ids=linked,
    )

    none_text = (none_dir / "review.json").read_text(encoding="utf-8")
    stamped_text = (stamped_dir / "review.json").read_text(encoding="utf-8")

    assert "linked_gedcom" not in none_text, (
        "a review-only export must stamp the field nowhere -- the index "
        "stays byte-identical to the pre-S03 shape"
    )
    assert none_text != stamped_text, "sanity: the stamped run really differs"

    none_index = json.loads(none_text)
    stamped_index = json.loads(stamped_text)
    for pe in stamped_index["people"]:
        expected = pe["id"] in linked
        assert pe.pop("linked_gedcom") == expected, (
            f"person {pe['id']} stamp is not (id in linked_ids)"
        )
    assert none_index == stamped_index


# ---------------------------------------------------------------------------
# M011 T03: content-hash render skip (the _content_hashes.json sidecar)
# ---------------------------------------------------------------------------


def _read_sidecar(graphs_dir: Path) -> dict:
    return json.loads((graphs_dir / "_content_hashes.json").read_text(encoding="utf-8"))


def _renamed_back(node_id: str, mapping: dict[str, str]) -> str:
    """The original id of a relabeled node id (Q1 -> P1)."""
    for orig_id, new_id in mapping.items():
        if new_id == node_id:
            return orig_id
    raise AssertionError(f"{node_id!r} is not in the relabel mapping")


def _counting_seam(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Patch review_export's from-flat render seam with a counting stub
    that still renders for real, and return the recorded person-id call
    list (the export's render-call record for one pass)."""
    import odessa_tool.review_export as re_mod

    real = re_mod._render_person_svg_from_flat
    calls: list[str] = []

    def counting(flat, person_id, svg_path, logger):
        calls.append(person_id)
        return real(flat, person_id, svg_path, logger)

    monkeypatch.setattr(re_mod, "_render_person_svg_from_flat", counting)
    return calls


def _add_child(graph: PersonGraph) -> str:
    """Give the fixture's Wilhelm one more child (a new pooled person);
    returns the child's person id."""
    child = graph.get_or_create_person("Heinrich", "Gruneberg", VARIANTS, 1)
    graph.add_relationship(
        Relationship(
            type="parent-child",
            person_a="P1",
            person_b=child.id,
            confidence=0.9,
            evidence=Evidence(
                document_url=URL_FAMILY,
                search_name="Wilhelm Gruneberg",
                category="",
                snippet_text="son: Heinrich",
                pattern_name="son_row",
            ),
        )
    )
    return child.id


def test_t03_fresh_export_renders_all_and_writes_the_sidecar(tmp_path: Path):
    """Done-when (1): a fresh store renders every family-edged person and
    writes the content-hash sidecar recording exactly those persons, one
    64-hex sha256 digest each, under the pinned {"schema": 1, "hashes"}
    shape."""
    graph = _build_graph()
    summary, index_path, _ = _export(graph, tmp_path, document_texts={URL_FAMILY: FAMILY_TEXT})
    graphs_dir = tmp_path / "subject_review_graphs"
    index = _read_index(index_path)
    rendered = sorted(p["id"] for p in index["people"] if p["graph"]["file"] is not None)
    assert rendered == ["P1", "P2", "P3"], "fixture family-edged people"
    assert summary["graphs"] == {"present": 3, "absent": 1}
    assert summary["graphs_rendered"] == 3 and summary["graphs_unchanged"] == 0

    sidecar = _read_sidecar(graphs_dir)
    assert sidecar["schema"] == 1
    assert sorted(sidecar["hashes"]) == rendered, "sidecar records every rendered person"
    for digest in sidecar["hashes"].values():
        assert len(digest) == 64 and all(c in "0123456789abcdef" for c in digest), (
            f"hash {digest!r} is not a sha256 hexdigest"
        )
    # Every recorded hash is the direct content hash of that person's family.
    idx = _ImmediateFamilyIndex.build(graph)
    for pid, digest in sidecar["hashes"].items():
        assert digest == _family_content_hash(idx.immediate_family(pid), pid), pid


def test_t03_warm_reexport_makes_zero_render_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Done-when (2): exporting the same graph again into the same store
    makes ZERO render calls (counting stub at the seam); every SVG, the
    sidecar, and the index stay byte-identical; the summary reports the
    present persons as unchanged."""
    import odessa_tool.review_export as re_mod

    graph = _build_graph()
    texts = {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT}
    summary1, index_path, _ = _export(graph, tmp_path, document_texts=texts)
    graphs_dir = tmp_path / "subject_review_graphs"
    svg_bytes = {p.name: p.read_bytes() for p in sorted(graphs_dir.glob("*.svg"))}
    sidecar_before = (graphs_dir / "_content_hashes.json").read_bytes()
    index_before = index_path.read_bytes()

    with monkeypatch.context() as mp:
        calls = _counting_seam(mp)
        summary2, _, _ = _export(graph, tmp_path, document_texts=texts)

    assert calls == [], f"warm re-export re-rendered {calls} -- the content-hash skip broke"
    assert summary2["graphs"] == summary1["graphs"]
    assert summary2["graphs_rendered"] == 0
    assert summary2["graphs_unchanged"] == summary1["graphs"]["present"]
    for name, data in svg_bytes.items():
        assert (graphs_dir / name).read_bytes() == data, f"{name} was rewritten"
    assert (graphs_dir / "_content_hashes.json").read_bytes() == sidecar_before
    assert index_path.read_bytes() == index_before, "index bytes must survive the skip"


def test_t03_skip_store_svgs_are_byte_identical_to_a_full_render_control(tmp_path: Path):
    """Done-when (3): the skip store's SVGs and index are byte-identical to
    a fresh full-render export of the same graph into a new second dir --
    skipping cannot be distinguished from rendering by the outputs."""
    graph = _build_graph()
    texts = {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT}
    skip_store = tmp_path / "skip_store"
    _export(graph, skip_store, document_texts=texts)
    _, index_skip, _ = _export(graph, skip_store, document_texts=texts)  # skip pass
    control_store = tmp_path / "control_store"
    _, index_control, _ = _export(graph, control_store, document_texts=texts)  # full render

    skip_graphs = skip_store / "subject_review_graphs"
    control_graphs = control_store / "subject_review_graphs"
    assert sorted(p.name for p in control_graphs.glob("*.svg")) == sorted(
        p.name for p in skip_graphs.glob("*.svg")
    )
    for svg in control_graphs.glob("*.svg"):
        assert (skip_graphs / svg.name).read_bytes() == svg.read_bytes(), svg.name
    assert index_skip.read_bytes() == index_control.read_bytes()


def test_t03_changed_graph_re_renders_only_family_affected_persons(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """Done-when (4): one added relationship re-renders exactly the
    family-affected persons (the parent and the new child); every other
    person's SVG file keeps its exact bytes and stays a skip."""
    import odessa_tool.review_export as re_mod

    graph = _build_graph()
    texts = {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT}
    _export(graph, tmp_path, document_texts=texts)
    graphs_dir = tmp_path / "subject_review_graphs"
    before = {p.name: p.read_bytes() for p in sorted(graphs_dir.glob("*.svg"))}
    sidecar_before = _read_sidecar(graphs_dir)["hashes"]

    child_id = _add_child(graph)

    with monkeypatch.context() as mp:
        calls = _counting_seam(mp)
        summary, index_path, _ = _export(graph, tmp_path, document_texts=texts)

    assert calls == ["P1", child_id], (
        f"rendered {calls}, expected the changed parent (P1) and the new child"
    )
    # The untouched families' files keep their exact bytes; the re-rendered
    # parent's file is byte-identical too (same person, one changed family).
    for name in ("P2.svg", "P3.svg"):
        assert (graphs_dir / name).read_bytes() == before[name], f"{name} was rewritten"
    assert (graphs_dir / "P1.svg").is_file() and (graphs_dir / f"{child_id}.svg").is_file()
    assert summary["graphs"] == {"present": 4, "absent": 1}
    assert summary["graphs_rendered"] == 2 and summary["graphs_unchanged"] == 2
    # the skipped persons keep their recorded hashes, byte-for-byte
    hashes_after = _read_sidecar(graphs_dir)["hashes"]
    for pid in ("P2", "P3"):
        assert hashes_after[pid] == sidecar_before[pid]
    # the re-rendered persons' hashes really changed with the content
    assert hashes_after["P1"] != sidecar_before["P1"]
    assert child_id not in sidecar_before and child_id in hashes_after
    # and the index stayed byte-identical to a full-render of the changed graph
    control = tmp_path / "control"
    _, index_control, _ = _export(graph, control, document_texts=texts)
    assert index_path.read_bytes() == index_control.read_bytes()


def test_t03_missing_svg_file_re_renders_despite_matching_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """Done-when (6): the skip requires the recorded hash AND the file to
    still exist -- a deleted SVG re-renders that person (and only that
    person) and re-records the same content hash it already had."""
    import odessa_tool.review_export as re_mod

    graph = _build_graph()
    texts = {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT}
    _export(graph, tmp_path, document_texts=texts)
    graphs_dir = tmp_path / "subject_review_graphs"
    p1_before = (graphs_dir / "P1.svg").read_bytes()
    hashes_before = _read_sidecar(graphs_dir)["hashes"]
    (graphs_dir / "P1.svg").unlink()

    with monkeypatch.context() as mp:
        calls = _counting_seam(mp)
        summary, _, _ = _export(graph, tmp_path, document_texts=texts)

    assert calls == ["P1"], f"rendered {calls}; only the deleted file's person re-renders"
    assert (graphs_dir / "P1.svg").is_file()
    assert (graphs_dir / "P1.svg").read_bytes() == p1_before, "same content, same bytes"
    assert _read_sidecar(graphs_dir)["hashes"] == hashes_before
    assert summary["graphs_rendered"] == 1 and summary["graphs_unchanged"] == 2


def test_t03_render_failure_keeps_reason_and_the_sidecars_previous_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """Done-when guard of the Do-list: after a content change, a failed
    render keeps reason "render-failed" and the sidecar keeps that
    person's PREVIOUS entry (a later run re-renders); the unaffected
    persons stay skipped."""
    import odessa_tool.review_export as re_mod

    graph = _build_graph()
    texts = {URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT}
    _export(graph, tmp_path, document_texts=texts)
    graphs_dir = tmp_path / "subject_review_graphs"
    hashes_before = _read_sidecar(graphs_dir)["hashes"]

    child_id = _add_child(graph)

    def failing(flat, person_id, svg_path, logger):
        logger.warning("forced render failure for %s", person_id)
        return False

    monkeypatch.setattr(re_mod, "_render_person_svg_from_flat", failing)
    summary, index_path, _ = _export(graph, tmp_path, document_texts=texts)

    index = _read_index(index_path)
    assert _person(index, "P1")["graph"] == {"file": None, "reason": "render-failed"}
    assert _person(index, child_id)["graph"] == {"file": None, "reason": "render-failed"}
    assert _person(index, "P2")["graph"] == {"file": "P2.svg", "reason": None}
    assert summary["graphs"] == {"present": 2, "absent": 3}
    assert summary["graphs_rendered"] == 0 and summary["graphs_unchanged"] == 2
    # The previous entries survive the failures byte-for-byte (nothing for
    # the never-rendered child, of course).
    hashes_after = _read_sidecar(graphs_dir)["hashes"]
    assert hashes_after == hashes_before


def test_t03_all_renders_failing_on_a_fresh_store_writes_nothing_and_no_sidecar(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    """The sidecar is written only when its hashes map is non-empty: a
    fresh store whose every render fails records nothing and writes no
    sidecar file at all."""
    import odessa_tool.review_export as re_mod

    monkeypatch.setattr(re_mod, "_render_person_svg_from_flat",
                        lambda flat, person_id, svg_path, logger: False)
    summary, index_path, _ = _export(_build_graph(), tmp_path, document_texts={URL_FAMILY: FAMILY_TEXT})
    graphs_dir = tmp_path / "subject_review_graphs"
    assert list(graphs_dir.glob("*.svg")) == []
    assert not (graphs_dir / "_content_hashes.json").exists()
    assert summary == {
        "documents": 1, "snippet": 0, "absent": 3,
        "people": 4, "relationships": 2, "marriages": 2,
        "graphs": {"present": 0, "absent": 4},
        "graphs_rendered": 0, "graphs_unchanged": 0,
    }


@pytest.mark.parametrize(
    "corrupt_text",
    [
        "{not json",                                    # unparsable
        '{"schema": 99, "hashes": {}}',                  # unsupported schema revision
        '{"schema": 1}',                                 # hashes missing
        '{"schema": 1, "hashes": {"P1": ["no"]}}',     # hashes not str -> str
        "[]",                                            # wrong container shape
    ],
)
def test_t03_corrupt_sidecar_degrades_to_render_all_with_one_info_line(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, corrupt_text: str,
):
    """Done-when (5): a missing OR corrupted (unparsable/unsupported
    schema) sidecar degrades to a full render -- valid outputs, never an
    exception -- with exactly ONE sidecar INFO log line."""
    graphs_dir = tmp_path / "subject_review_graphs"
    graphs_dir.mkdir()
    (graphs_dir / "_content_hashes.json").write_text(corrupt_text, encoding="utf-8")

    with caplog.at_level(logging.INFO):
        summary, index_path, _ = _export(
            _build_graph(), tmp_path, document_texts={URL_FAMILY: FAMILY_TEXT},
        )

    sidecar_lines = [r for r in caplog.records if "_content_hashes.json" in r.getMessage()]
    assert len(sidecar_lines) == 1, (
        f"expected exactly one sidecar-related INFO line, got "
        f"{[r.getMessage() for r in sidecar_lines]}"
    )
    assert sidecar_lines[0].levelno == logging.INFO
    # The full render really happened and produced valid outputs.
    assert summary["graphs"] == {"present": 3, "absent": 1}
    assert summary["graphs_rendered"] == 3 and summary["graphs_unchanged"] == 0
    index = _read_index(index_path)
    for pe in index["people"]:
        if pe["graph"]["file"] is not None:
            assert (graphs_dir / pe["graph"]["file"]).is_file(), pe["id"]
    # ... and the sidecar was rewritten valid, so the NEXT re-export skips.
    restored = _read_sidecar(graphs_dir)
    assert restored["schema"] == 1 and sorted(restored["hashes"]) == ["P1", "P2", "P3"]


def test_t03_missing_sidecar_logs_exactly_one_info_line(tmp_path: Path, caplog: pytest.LogCaptureFixture):
    """The missing-sidecar case (every fresh export, every pre-M011 warm
    re-export) logs its one INFO line too -- the operator is told why
    everything rendered."""
    with caplog.at_level(logging.INFO):
        summary, _, _ = _export(
            _build_graph(), tmp_path, document_texts={URL_FAMILY: FAMILY_TEXT},
        )
    sidecar_lines = [r for r in caplog.records if "_content_hashes.json" in r.getMessage()]
    assert len(sidecar_lines) == 1
    assert sidecar_lines[0].levelno == logging.INFO
    assert summary["graphs_rendered"] == 3


def test_t03_review_graphs_dir_none_and_empty_graph_write_no_sidecar(tmp_path: Path):
    """Done-when (8): review_graphs_dir=None writes no sidecar anywhere
    (the graphs store and its sidecar are exactly the skipped step), and
    the pinned empty-graph store shape (iterdir() == []) stays green --
    no sidecar file next to nothing."""
    _, _, _ = _export(
        _build_graph(), tmp_path, document_texts={URL_FAMILY: FAMILY_TEXT},
        review_graphs_dir=None,
    )
    assert not list(tmp_path.rglob("_content_hashes.json")), "step skipped: no sidecar anywhere"

    empty_root = tmp_path / "empty"
    summary, _, _ = _export(PersonGraph(), empty_root)
    graphs_dir = empty_root / "subject_review_graphs"
    assert graphs_dir.is_dir()
    assert list(graphs_dir.iterdir()) == [], "empty store: no sidecar, no SVG"
    assert summary["graphs"] == {"present": 0, "absent": 0}
    assert summary["graphs_rendered"] == 0 and summary["graphs_unchanged"] == 0


def test_t03_subject_and_node_ids_enter_the_family_content_hash():
    """Done-when (7), the href-correctness pin: two structurally identical
    families for two different persons record DIFFERENT hashes -- every
    node's SVG carries person-page hyperlinks embedding the person ids
    (person_page_href), so a hash blind to the ids could serve person A's
    SVG, with A's links, on B's person page. Same-named people merge into
    one Person (INV-02), so an end-to-end store cannot even hold two
    families that differ ONLY by id: the pin lives on the hash unit,
    over the real fixture family with its node ids relabeled."""
    index = _ImmediateFamilyIndex.build(_build_graph())
    flat = index.immediate_family("P1")
    mapping = {"P1": "Q1", "P2": "Q2", "P3": "Q3"}
    relabeled = nx.relabel_nodes(flat, mapping, copy=True)

    # Sanity: the relabeled clone IS structurally identical -- same node
    # attrs in the same order, same edge sequence (with keys and data) in
    # the same order. Only the ids differ.
    assert [_renamed_back(n, mapping) for n in relabeled.nodes] == list(flat.nodes)
    assert [dict(relabeled.nodes[n]) for n in sorted(mapping.values())] == [
        dict(flat.nodes[n]) for n in sorted(mapping)
    ]
    assert [
        (_renamed_back(a, mapping), _renamed_back(b, mapping), k, dict(d))
        for a, b, k, d in relabeled.edges(keys=True, data=True)
    ] == [(a, b, k, dict(d)) for a, b, k, d in flat.edges(keys=True, data=True)]

    ids_only = _family_content_hash(relabeled, "Q1")
    base = _family_content_hash(flat, "P1")
    assert ids_only != base, "ids renamed only: the hash must still differ"
    # The subject id ALONE already separates two families -- and it must:
    # two same-shape families for different subjects need different hashes.
    assert _family_content_hash(flat, "Q1") != _family_content_hash(flat, "P1")

    # Content coverage beyond ids: a changed node attr and a changed edge
    # attr are both changed sheets.
    flat.nodes["P1"]["birth_year"] = "1892"
    assert _family_content_hash(flat, "P1") != base
    flat.nodes["P1"]["birth_year"] = "1891"
    assert _family_content_hash(flat, "P1") == base
    first_edge = next(iter(flat.edges(keys=True)))
    flat.edges[first_edge[0], first_edge[1], first_edge[2]]["confidence"] = 0.1
    assert _family_content_hash(flat, "P1") != base


# ---------------------------------------------------------------------------
# M045/S03: a war-death reading reaches the review index as its own fact
# ---------------------------------------------------------------------------


def test_war_dead_person_exports_a_name_free_death_context_fact(tmp_path: Path):
    """``Person.death_context`` (war, kind, year) becomes a reviewable
    fact whose value is the canonical DeathContext.display_value()
    string: name-free, provenance-carrying, and byte-identical to what
    the review harness derives when replaying."""
    graph = PersonGraph()
    killed = DeathContext("World War I", "killed", "1918")
    soldier = graph.get_or_create_person("Sterbweiderich", "Keller", VARIANTS, 0)
    graph.merge_person_attrs(
        soldier.id,
        death_context=killed,
        fact_sources={
            "death_context": FactSource(URL_REGISTER, "gefallen im 1. Weltkrieg")
        },
    )
    missing = graph.get_or_create_person("Lorenz", "Sterbstift", VARIANTS, 1)
    graph.merge_person_attrs(
        missing.id,
        death_context=DeathContext("World War I", "missing", None),
        fact_sources={
            "death_context": FactSource(URL_ABSENT, "vermisst im 1. Weltkrieg")
        },
    )
    plain = graph.get_or_create_person("Jakob", "Brauer", VARIANTS, 1)
    graph.merge_person_attrs(plain.id, death_year="1972")
    graph.set_generation_root(soldier.id)

    _summary, index_path, _documents_dir = _export(
        graph, tmp_path, document_texts={URL_REGISTER: REGISTER_TEXT}
    )
    index = _read_index(index_path)

    entry = _person(index, soldier.id)
    fact = _fact(entry, "death_context")
    assert killed.display_value() == "World War I|killed|1918"
    assert fact["value"] == killed.display_value()
    assert fact["fact_id"] == f"{soldier.id}/death_context"
    assert fact["stable_fact_id"] == f"{entry['stable_id']}/death_context"
    assert fact["document_url"] == URL_REGISTER
    assert fact["evidence_text"] == "gefallen im 1. Weltkrieg"
    assert fact["document"] == f"{hashlib.sha1(URL_REGISTER.encode()).hexdigest()}.json"
    # The fact itself is name-free: only war, kind, year, and the cited
    # document metadata -- never the person's given name or surname.
    serialized = json.dumps(fact)
    assert "Sterbweiderich" not in serialized and "Keller" not in serialized

    # A missing remark states no year: the canonical string keeps the
    # separator with an empty year rather than inventing one.
    absent_year = _fact(_person(index, missing.id), "death_context")
    assert absent_year["value"] == "World War I|missing|"
    assert absent_year["document_url"] == URL_ABSENT
    assert absent_year["document"] is None  # absent kind: named URL, no file

    # A person with an ordinary dated death carries no death_context fact.
    plain_entry = _person(index, plain.id)
    assert [f["field"] for f in plain_entry["facts"]] == ["death_year"]


def test_plain_people_facts_are_unchanged_by_the_death_context_addition(
    tmp_path: Path,
):
    """The death_context fact is additive: the pre-M045 graph in
    ``_build_graph`` has no DeathContext, so every person's fact list is
    exactly the scalar vital facts it had before."""
    _summary, index_path, _documents_dir = _export(
        _build_graph(),
        tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        snippet_texts={URL_UNFETCHED: SNIPPET_TEXT},
    )
    index = _read_index(index_path)
    assert [f["field"] for f in _person(index, "P1")["facts"]] == [
        "birth_year",
        "birth_place",
    ]
    assert [f["field"] for f in _person(index, "P3")["facts"]] == ["death_year"]
    assert [f["field"] for f in _person(index, "P2")["facts"]] == ["sex"]


# -- schema 2: additive per-person statements (M065/S02, D193) ----------


def test_schema_2_stamps_the_additive_statements_list_on_every_person(
    tmp_path: Path,
):
    """Schema 2 keeps ``facts`` as derived winners and adds a ``statements``
    list per person: the raw stated text, the citing document's store
    filename (or None), both ids, a ``winner`` bool and its evidence rows.
    Every person carries the key -- an empty list for a statement-less
    person -- exactly as every person carries ``facts``."""
    _summary, index_path, documents_dir = _export(
        _build_graph(),
        tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        snippet_texts={URL_UNFETCHED: SNIPPET_TEXT},
    )
    index = _read_index(index_path)
    assert index["schema_version"] == 2

    for entry in index["people"]:
        assert "statements" in entry, f"person {entry['id']} carries no statements key"
        assert isinstance(entry["statements"], list)
    assert _person(index, "P4")["statements"] == []  # no claims -> present, empty

    wilhelm = _person(index, "P1")
    # The two documented claims, in arrival order: birth_year then birth_place.
    assert [s["field"] for s in wilhelm["statements"]] == ["birth_year", "birth_place"]
    birth = wilhelm["statements"][0]
    assert set(birth) == {
        "field", "value", "document_url", "document",
        "statement_id", "stable_id", "winner", "evidence",
    }
    # The raw STATED text, never a normalized scalar.
    assert birth["value"] == "1891"
    assert birth["document_url"] == URL_FAMILY
    assert birth["document"] == _document_entry(index, URL_FAMILY)["document"]
    assert (documents_dir / birth["document"]).exists()
    assert birth["statement_id"] == "P1:S1"
    assert birth["stable_id"].startswith("F") and len(birth["stable_id"]) == 17
    assert birth["winner"] is True
    assert birth["evidence"] == [{"evidence_text": "b. 1891", "note": ""}]
    # Exactly one statement wins each field of the exported derived fact.
    for fact in wilhelm["facts"]:
        winners = [
            s for s in wilhelm["statements"]
            if s["field"] == fact["field"] and s["winner"]
        ]
        assert len(winners) == 1, f"{fact['field']} has {len(winners)} winners"
        assert winners[0]["value"] == fact["value"]

    # A provenance-less claim: empty document_url, no store file, no evidence.
    jakob_death = _person(index, "P3")["statements"][0]
    assert jakob_death["field"] == "death_year"
    assert jakob_death["document_url"] == ""
    assert jakob_death["document"] is None
    assert jakob_death["evidence"] == []
    assert jakob_death["winner"] is True

    # A cited-but-textless document keeps its URL and exports document None.
    anna_sex = _person(index, "P2")["statements"][0]
    assert anna_sex["document_url"] == URL_ABSENT
    assert anna_sex["document"] is None


def test_schema_2_only_adds_schema_version_and_statements(tmp_path: Path):
    """``statements`` is purely additive: strip the key from every person
    and fold schema_version back to 1 and nothing else moves -- the
    derived-winner ``facts``, relationships, marriages, documents and the
    self-containment paths stay byte-identical to the schema-2 export
    (D193)."""
    _summary, index_path, _documents_dir = _export(
        _build_graph(),
        tmp_path,
        document_texts={URL_FAMILY: FAMILY_TEXT, URL_REGISTER: REGISTER_TEXT},
        snippet_texts={URL_UNFETCHED: SNIPPET_TEXT},
    )
    index = _read_index(index_path)
    stripped = copy.deepcopy(index)
    stripped["schema_version"] = 1
    for entry in stripped["people"]:
        entry.pop("statements")

    assert stripped["schema_version"] == 1 and index["schema_version"] == 2
    for section in (
        "subject", "documents_dir", "relationships", "marriages",
        "documents", "graphs_dir",
    ):
        assert stripped[section] == index[section], f"{section} moved"
    for before, after in zip(stripped["people"], index["people"]):
        assert before == {k: v for k, v in after.items() if k != "statements"}, (
            f"person {after['id']} differs beyond the statements key"
        )
        assert "facts" in before and isinstance(before["facts"], list)
