"""Tests for scripts/non_bessarabian_coverage.py -- the offline, name-free
non-Bessarabian coverage audit (M053/S01).

These tests pin the audit's contract with hand-built synthetic corpora only:
a review index plus its documents store, the sibling kinship CSV, and a
warm response cache written through the real ``cache_store.write_entry``
shape.  Nothing here reads ``odessa_results/`` or ``.odessa_cache``; every
name is drawn from ``SYNTHETIC_POOL`` (scripts/scan_personal_data.py) and
every URL uses ``example.invalid`` (INV-05).

The load-bearing assertions:

* a blood relative's name is found in the FULL stored document text even
  when it sits beyond the 1,500-char ``SearchHit.snippet`` cap;
* coverage is provenance -- a person fact's ``document_url`` or a
  relationship's ``evidence.document_url`` covers the pair;
* ``--statement-mode`` swaps only the provenance definition: coverage then
  reads each person's ``statements[].document_url`` (parser reach, losing
  claims included) plus the unchanged relationship evidence, so statement
  coverage is a strict superset of winner coverage over an identical record
  set and its ``covered`` can approach what the engine actually parsed (the
  F2 shape: winner 12 of 81 blood pairs, statement ~66) without moving the
  standing winner baseline; the record carries a top-level ``mode`` and
  ``--compare`` refuses a cross-mode baseline;
* a stored document with no fact or edge for the person stays uncovered;
* a strict blood relative's source URL with no readable stored text is a
  record, is listed as a missing source URL, and is reported as absent from
  the export store;
* per-category and per-format aggregation is deterministic across builds;
  the ``--json`` record's schema is pinned (top-level and totals keys) and
  carries no timestamp or date;
* stdout and the ``--json`` record carry no person name and no row text, and
  ``--compare`` never echoes the baseline path;
* an absent corpus exits 0 with an explicit message (never a fabricated
  baseline), while a present-but-broken input exits 2 with one stderr line
  naming the offending file;
* ``--compare`` reads a saved ``--json`` baseline and prints the delta for
  records/covered/uncovered, the per-category split, every refusal code and
  the missing source URLs -- and a missing, corrupt, foreign-schema or
  malformed baseline exits 2 instead of printing a fabricated delta.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from odessa_tool import cache_store
from odessa_tool.parsing import parse_results


def _load_coverage_module():
    """Load scripts/non_bessarabian_coverage.py from its repo path -- scripts/
    is not an importable package (same pattern test_survey_non_bessarabian.py
    uses for its survey)."""
    path = Path(__file__).parent.parent / "scripts" / "non_bessarabian_coverage.py"
    spec = importlib.util.spec_from_file_location("non_bessarabian_coverage", path)
    assert spec is not None and spec.loader is not None, (
        "the coverage audit must stay importable from scripts/"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_COVERAGE = _load_coverage_module()

# ---------------------------------------------------------------------------
# Synthetic fixture vocabulary (SYNTHETIC_POOL names, example.invalid URLs)
# ---------------------------------------------------------------------------

#: Document URLs.  Absolute hrefs keep ``parsing.parse_results`` from needing
#: a base URL when the cache mapping is rebuilt.
_STPETE_URL = "https://example.invalid/collections/stpete/city_register.txt"
_WAR_URL = "https://example.invalid/collections/war/village_list.txt"
_SHIP_URL = "https://example.invalid/collections/ship/passenger_list.txt"
_REL_URL = "https://example.invalid/collections/church/relationship.txt"
_BESS_URL = "https://example.invalid/collections/bess/family_sheet.txt"

#: A second document naming P1 whose claim LOST the merge: it never appears
#: in ``facts`` (winner provenance), only in ``statements`` (parser reach).
#: This is the F2 shape at n=1 -- the gap statement mode exists to measure.
_SECOND_URL = "https://example.invalid/collections/census/second_list.txt"
_SECOND_TEXT = "Jakob Moosbeck appears in a later census listing.\n"

#: The prose text of each stored document.  The filler pushes the second
#: person's name past offset 1,500 so a snippet-based matcher would miss it.
_SNIPPET_CAP = 1500
_FILLER = "ordinary paragraph text. " * 100  # 2,500 chars, no name tokens
_ROW_TEXT_FRAGMENT = "recorded in a city register"
_LATE_NAME_FRAGMENT = "appears only after the cap"

_STPETE_TEXT = (
    f"Jakob Moosbeck {_ROW_TEXT_FRAGMENT}.\n"
)
_WAR_TEXT = (
    _FILLER
    + "\nAdele Farnwald and Emil Kessler "
    + f"{_LATE_NAME_FRAGMENT}.\n"
)
_REL_TEXT = "Jakob Moosbeck and Adele Farnwald appear in one church entry.\n"
_BESS_TEXT = "Jakob Moosbeck appears in a Bessarabian family sheet.\n"


# ---------------------------------------------------------------------------
# Fixture builders
# ---------------------------------------------------------------------------


def _person(
    person_id: str,
    given: str,
    surname: str,
    *,
    facts: list[dict] | None = None,
    sources: list[str] | None = None,
    statements: list[dict] | None = None,
) -> dict:
    """One review-index person entry, shaped like review_export._person_entry's
    name/fact/source/statement fields (only the fields the audit reads).

    ``statements`` is the additive schema-2 list (D193): one entry per
    distinct ``(field, value, document_url)`` claim, winner flag included.
    An entry without it carries an empty list, which is what "no statement
    provenance recorded" honestly means.
    """
    return {
        "id": person_id,
        "primary_given": given,
        "primary_surname": surname,
        "facts": list(facts or []),
        "sources": list(sources or []),
        "statements": list(statements or []),
    }


def _document_store(root: Path, documents: dict[str, dict]) -> tuple[str, list[dict]]:
    """Write a documents store under ``root`` and return (dir name, entries).

    ``documents`` maps URL -> {"text": ...} for a stored document, or
    {"kind": "absent"} for an index entry with no file (the URL the graph
    cited but the export could not store).
    """
    dir_name = "Corpus_review_documents"
    store = root / dir_name
    store.mkdir()
    entries: list[dict] = []
    for index, (url, spec) in enumerate(documents.items()):
        kind = spec.get("kind", "document")
        if kind == "absent":
            entries.append({"url": url, "kind": "absent", "document": None,
                            "truncated": None})
            continue
        filename = f"document_{index}.json"
        (store / filename).write_text(
            json.dumps({"url": url, "kind": kind, "text": spec["text"],
                        "truncated": False}),
            encoding="utf-8",
        )
        entries.append({"url": url, "kind": kind, "document": filename,
                        "truncated": False})
    return dir_name, entries


def _write_export(
    root: Path,
    people: list[dict],
    documents: dict[str, dict],
    relationships: list[dict] | None = None,
    schema_version: int = 1,
) -> Path:
    """Write one review index plus its documents store.

    ``schema_version`` defaults to 1 (the standing winner-mode fixtures); the
    statement-mode fixtures pass 2, the schema that adds ``statements``.  The
    audit's loader accepts both.
    """
    documents_dir, entries = _document_store(root, documents)
    index = {
        "schema_version": schema_version,
        "subject": {"given": "Lydia", "surname": "Achterberg"},
        "documents_dir": documents_dir,
        "people": people,
        "relationships": list(relationships or []),
        "marriages": [],
        "documents": entries,
    }
    index_path = root / "Corpus_review.json"
    index_path.write_text(json.dumps(index), encoding="utf-8")
    return index_path


def _write_kinship(index_path: Path, rows: list[tuple[str, str, str, str, str]]) -> Path:
    """Write the sibling ``<base>_kinship.csv`` the audit reads.

    Rows are ``(id, given, surname, degree, kinship_type)``; only id, degree
    and kinship_type are read by the audit.
    """
    kinship_path = _COVERAGE.sibling_kinship_csv(index_path)
    lines = ["id,given,surname,degree,kinship_type"]
    lines.extend(",".join(row) for row in rows)
    kinship_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return kinship_path


def _write_cache(cache_dir: Path, pages: list[tuple[str, list[str]]]) -> None:
    """Write synthetic category-search responses through the real cache API.

    Each page's HTML carries one ``<dt>`` block per document URL, the shape
    ``parsing.parse_results`` accepts; the request record names the category,
    which is how the audit scopes a document.
    """
    cache_dir.mkdir()
    for page_index, (category, urls) in enumerate(pages):
        blocks = "".join(
            f'<dt><a href="{url}">Document {page_index}-{url_index}</a> '
            "a descriptive result line long enough to parse.</dt>"
            for url_index, url in enumerate(urls)
        )
        page_url = f"https://example.invalid/search/{page_index}"
        entry = {
            "status_code": 200,
            "url": page_url,
            "text": f"<html><body><dl>{blocks}</dl></body></html>",
            "headers": {"Content-Type": "text/html"},
            "request": {
                "method": "POST",
                "url": page_url,
                "params": None,
                "data": {"query": "query", "db": "1"},
                "search_name": "query",
                "search_category": category,
                "at": "2026-01-01T00:00:00+00:00",
            },
        }
        key = cache_store.cache_key("POST", page_url, None, entry["request"]["data"])
        cache_store.write_entry(cache_dir, key, entry)


def _main_fixture(root: Path) -> tuple[Path, Path]:
    """The shared corpus: a fact-covered record, an uncovered full-text
    record beyond the snippet cap, an uncovered missing-source record, and a
    non-blood person whose name matches (and must not count)."""
    people = [
        _person(
            "P1", "Jakob", "Moosbeck",
            facts=[{"field": "birth_year", "value": "1850",
                    "document_url": _STPETE_URL}],
            sources=[_STPETE_URL],
        ),
        _person("P2", "Adele", "Farnwald", sources=[_WAR_URL, _SHIP_URL]),
        _person("P3", "Emil", "Kessler"),
    ]
    documents = {
        _STPETE_URL: {"text": _STPETE_TEXT},
        _WAR_URL: {"text": _WAR_TEXT},
    }
    index_path = _write_export(root, people, documents)
    _write_kinship(index_path, [
        ("P1", "Jakob", "Moosbeck", "1", "blood"),
        ("P2", "Adele", "Farnwald", "2", "blood"),
        ("P3", "Emil", "Kessler", "", "self"),
    ])
    cache_dir = root / ".odessa_cache"
    _write_cache(cache_dir, [
        ("St. Petersburg Archives", [_STPETE_URL]),
        ("War Records", [_WAR_URL]),
        ("Ship and Immigration", [_SHIP_URL]),
    ])
    return index_path, cache_dir


def _statement_fixture(root: Path) -> tuple[Path, Path]:
    """A one-person, two-document disagreement -- the F2 shape in miniature.

    P1 is a strict blood relative whose name is in both stored documents.
    Document A supplies the derived (winning) ``birth_year`` fact and is
    cited by the winning statement; document B carries a losing claim
    (``1851`` against ``1850``), so it is invisible to winner provenance and
    visible only to statement provenance.
    """
    people = [_person(
        "P1", "Jakob", "Moosbeck",
        facts=[{"field": "birth_year", "value": "1850",
                "document_url": _STPETE_URL}],
        sources=[_STPETE_URL, _SECOND_URL],
        statements=[
            {"field": "birth_year", "value": "1850",
             "document_url": _STPETE_URL, "document": "document_0.json",
             "statement_id": "P1/birth_year/0",
             "stable_id": "stable/P1/birth_year/0",
             "winner": True, "evidence": []},
            {"field": "birth_year", "value": "1851",
             "document_url": _SECOND_URL, "document": "document_1.json",
             "statement_id": "P1/birth_year/1",
             "stable_id": "stable/P1/birth_year/1",
             "winner": False, "evidence": []},
        ],
    )]
    documents = {
        _STPETE_URL: {"text": _STPETE_TEXT},
        _SECOND_URL: {"text": _SECOND_TEXT},
    }
    index_path = _write_export(root, people, documents, schema_version=2)
    _write_kinship(index_path, [("P1", "Jakob", "Moosbeck", "1", "blood")])
    cache_dir = root / ".odessa_cache"
    _write_cache(cache_dir, [
        ("St. Petersburg Archives", [_STPETE_URL]),
        ("Census Records", [_SECOND_URL]),
    ])
    return index_path, cache_dir


def _tree_snapshot(root: Path) -> tuple:
    """Every file's relative path, size and mtime -- proves the audit wrote
    nothing (read-only contract)."""
    return tuple(sorted(
        (str(path.relative_to(root)), path.stat().st_size, path.stat().st_mtime_ns)
        for path in root.rglob("*") if path.is_file()
    ))


# ---------------------------------------------------------------------------
# Format sniffing
# ---------------------------------------------------------------------------


def test_committed_fixtures_are_sniffed_into_their_own_formats():
    """The local sniffer names each committed parser fixture its own format.

    The EWZ film/frame/birth and GEDLIST legend branches predate this audit's
    CEM branch and had no direct test; pinning all three against the fixture
    modules (not a hand-built header) is what keeps the per-format table's
    rows honest.  Imported inside the test so a fixture-module import error
    names the coverage audit rather than failing collection of this whole file.
    """
    from tests.test_non_bessarabian_cem import CEM_TEXT
    from tests.test_non_bessarabian_ewz import EWZ_TEXT
    from tests.test_non_bessarabian_gedlist import GEDLIST_TEXT

    assert _COVERAGE.detect_document_format(EWZ_TEXT) == _COVERAGE.FORMAT_EWZ
    assert _COVERAGE.detect_document_format(GEDLIST_TEXT) == _COVERAGE.FORMAT_GEDLIST
    assert _COVERAGE.detect_document_format(CEM_TEXT) == _COVERAGE.FORMAT_CEM


def test_committed_fixtures_have_their_known_data_row_counts():
    """The row counter reads each fixture's data rows below its own header.

    The counts are the fixtures' declared row totals (EWZ 6, GEDLIST 6, CEM
    7), so a sniffer that mislocates the header -- or a missing CEM branch --
    changes the number rather than passing silently.
    """
    from tests.test_non_bessarabian_cem import CEM_TEXT
    from tests.test_non_bessarabian_ewz import EWZ_TEXT
    from tests.test_non_bessarabian_gedlist import GEDLIST_TEXT

    assert _COVERAGE.document_row_count(EWZ_TEXT, _COVERAGE.FORMAT_EWZ) == 6
    assert _COVERAGE.document_row_count(GEDLIST_TEXT, _COVERAGE.FORMAT_GEDLIST) == 6
    assert _COVERAGE.document_row_count(CEM_TEXT, _COVERAGE.FORMAT_CEM) == 7


def test_format_cem_is_in_the_canonical_order_after_ewz_and_before_otherh():
    """``FORMAT_ORDER`` is the per-format table's row order, so CEM's slot is
    part of the deterministic-report contract."""
    order = _COVERAGE.FORMAT_ORDER

    assert _COVERAGE.FORMAT_CEM in order
    assert order.index(_COVERAGE.FORMAT_EWZ) < order.index(_COVERAGE.FORMAT_CEM)
    assert order.index(_COVERAGE.FORMAT_CEM) < order.index(_COVERAGE.FORMAT_OTHERH)


#: A cemetery-token header with no name label: the plot columns are there but
#: no column can attribute a person, so the family must not claim it.
_CEM_NO_NAME_HEADER = (
    "Cemetery".ljust(14)
    + "Death".ljust(14)
    + "Section".ljust(10)
    + "Lot".rjust(6)
    + "  "
    + "Row".rjust(4)
)
_CEM_NO_NAME_TEXT = (
    "Testdorf Cemetery Listings\n\n" + _CEM_NO_NAME_HEADER + "\n\n"
    + "Testdorf     1950          A          12     3\n"
    + "Alt Arcis    1951          A          13     4\n"
    + "Testdorf     1952          B          14     5\n"
)

#: One cemetery token is not a signature: a header carrying only ``Section``
#: alongside a name column is still an unrecognised columnar table.
_ONE_CEM_TOKEN_HEADER = (
    "Last, First".ljust(14)
    + "Section".ljust(14)
    + "Remarks".ljust(12)
    + "Year".rjust(6)
)
_ONE_CEM_TOKEN_TEXT = (
    "Testdorf Index\n\n" + _ONE_CEM_TOKEN_HEADER + "\n\n"
    + "Mustermann, Anna    A             note        1902\n"
    + "Mueller, Johann     A             note        1871\n"
    + "Weber, Maria        B             note        1884\n"
)


def test_cem_branch_needs_a_name_label():
    """Fail-closed boundary of the new branch: plot tokens without a name
    column fall through to ``OTHERH`` rather than inventing a CEM family."""
    assert _COVERAGE.detect_document_format(_CEM_NO_NAME_TEXT) == _COVERAGE.FORMAT_OTHERH


def test_cem_branch_needs_at_least_two_distinct_tokens():
    """One cemetery word among ordinary columns is not a CEM signature."""
    assert (
        _COVERAGE.detect_document_format(_ONE_CEM_TOKEN_TEXT)
        == _COVERAGE.FORMAT_OTHERH
    )


@pytest.mark.parametrize("empty", [None, "", "   \n\t\n"])
def test_empty_document_is_unknown_not_a_format(empty):
    """No text never reaches a format branch: the guard returns ``UNKNOWN``
    before ``is_columnar_register`` or the CEM regex is consulted."""
    assert _COVERAGE.detect_document_format(empty) == _COVERAGE.FORMAT_UNKNOWN
    assert _COVERAGE.document_row_count(empty, _COVERAGE.FORMAT_CEM) is None


# ---------------------------------------------------------------------------
# Full-text matching
# ---------------------------------------------------------------------------


def test_full_text_match_finds_a_name_beyond_the_snippet_cap(tmp_path):
    """The audit must match against the stored text, not ``SearchHit.snippet``.

    The premise is asserted on the real parser: the hit's snippet is capped
    at 1,500 characters and does not carry the name, while the stored full
    text does.
    """
    hit = parse_results(
        "<html><body><h3>File: <a href=\"%s\">Long document</a></h3>"
        "<pre>%s</pre></body></html>" % (_WAR_URL, _WAR_TEXT),
        search_name="", category_display="", source_url="",
    )[0]
    assert "Farnwald" not in hit.snippet, (
        "fixture premise: the name must sit beyond the snippet cap"
    )
    assert "Farnwald" in _WAR_TEXT

    index_path, cache_dir = _main_fixture(tmp_path)
    report = _COVERAGE.build_report(index_path, cache_dir=cache_dir)

    assert report["totals"]["records"] == 3
    assert report["totals"]["name_matches"] == 2
    # P2/_WAR_URL is a full-text match even though no snippet could show it.
    assert report["per_category"]["War Records"]["records"] == 1
    assert report["per_category"]["War Records"]["uncovered"] == 1


def test_name_beyond_the_cap_is_the_uncovered_stored_record(tmp_path):
    """A stored document that names the person but yields no fact or edge is
    an uncovered record -- and is counted as uncovered *with* stored text."""
    index_path, cache_dir = _main_fixture(tmp_path)
    report = _COVERAGE.build_report(index_path, cache_dir=cache_dir)

    assert report["totals"]["uncovered_with_stored_document"] == 1
    assert report["totals"]["uncovered_without_stored_document"] == 1


# ---------------------------------------------------------------------------
# Coverage is provenance
# ---------------------------------------------------------------------------


def test_person_fact_document_url_counts_as_covered(tmp_path):
    people = [_person(
        "P1", "Jakob", "Moosbeck",
        facts=[{"field": "birth_year", "value": "1850", "document_url": _STPETE_URL}],
    )]
    index_path = _write_export(tmp_path, people, {_STPETE_URL: {"text": _STPETE_TEXT}})
    _write_kinship(index_path, [("P1", "Jakob", "Moosbeck", "1", "blood")])
    cache_dir = tmp_path / ".odessa_cache"
    _write_cache(cache_dir, [("St. Petersburg Archives", [_STPETE_URL])])

    report = _COVERAGE.build_report(index_path, cache_dir=cache_dir)

    assert report["totals"]["records"] == 1
    assert report["totals"]["covered"] == 1
    assert report["totals"]["uncovered"] == 0
    assert report["per_category"]["St. Petersburg Archives"]["covered"] == 1


def test_relationship_evidence_document_url_counts_as_covered(tmp_path):
    """A relationship's evidence document covers both endpoints -- the same
    document yielded the edge for each of them."""
    people = [
        _person("P1", "Jakob", "Moosbeck", sources=[_REL_URL]),
        _person("P2", "Adele", "Farnwald", sources=[_REL_URL]),
    ]
    relationship = {
        "type": "sibling",
        "person_a": "P1",
        "person_b": "P2",
        "evidence": {"document_url": _REL_URL},
    }
    index_path = _write_export(
        tmp_path, people, {_REL_URL: {"text": _REL_TEXT}}, [relationship],
    )
    _write_kinship(index_path, [
        ("P1", "Jakob", "Moosbeck", "1", "blood"),
        ("P2", "Adele", "Farnwald", "1", "blood"),
    ])
    cache_dir = tmp_path / ".odessa_cache"
    _write_cache(cache_dir, [("War Records", [_REL_URL])])

    report = _COVERAGE.build_report(index_path, cache_dir=cache_dir)

    assert report["totals"]["records"] == 2
    assert report["totals"]["covered"] == 2
    assert report["totals"]["uncovered"] == 0


# ---------------------------------------------------------------------------
# Statement-mode coverage (--statement-mode): parser reach, not derived winner
# ---------------------------------------------------------------------------


def test_statement_mode_counts_the_losing_statements_document(tmp_path):
    """The F2 shape at n=1: winner provenance sees only the winning document,
    statement provenance also sees the document whose value lost the merge.

    The record set is identical -- statement mode moves the numerator, never
    the denominator -- so the two modes' ``covered`` numbers are comparable
    and the movement is exactly the losing claims.
    """
    index_path, cache_dir = _statement_fixture(tmp_path)

    winner = _COVERAGE.build_report(index_path, cache_dir=cache_dir)
    statement = _COVERAGE.build_report(
        index_path, cache_dir=cache_dir, statement_mode=True,
    )

    assert winner["mode"] == "winner"
    assert winner["totals"]["records"] == 2
    assert winner["totals"]["covered"] == 1
    assert winner["totals"]["uncovered"] == 1

    assert statement["mode"] == "statement"
    assert statement["totals"]["records"] == winner["totals"]["records"]
    assert statement["totals"]["covered"] == 2
    assert statement["totals"]["uncovered"] == 0


def test_statement_coverage_is_a_strict_superset_of_winner_coverage(tmp_path):
    """Over one corpus winner coverage is strictly smaller, and the extra
    document lands in its own category's ``covered`` count."""
    index_path, cache_dir = _statement_fixture(tmp_path)

    winner = _COVERAGE.build_report(index_path, cache_dir=cache_dir)
    statement = _COVERAGE.build_report(
        index_path, cache_dir=cache_dir, statement_mode=True,
    )

    assert winner["totals"]["covered"] < statement["totals"]["covered"]
    assert winner["totals"]["uncovered"] > statement["totals"]["uncovered"]
    # A (St. Petersburg Archives) is covered in both; B (Census Records) only
    # by statement provenance -- the losing statement's document.
    assert winner["per_category"]["St. Petersburg Archives"]["covered"] == 1
    assert winner["per_category"]["Census Records"]["covered"] == 0
    assert winner["per_category"]["Census Records"]["uncovered"] == 1
    assert statement["per_category"]["St. Petersburg Archives"]["covered"] == 1
    assert statement["per_category"]["Census Records"]["covered"] == 1
    assert statement["per_category"]["Census Records"]["uncovered"] == 0


def test_relationship_evidence_still_covers_both_endpoints_in_statement_mode(tmp_path):
    """Relationships carry no statements, so statement mode keeps the same
    evidence loop: one edge document still covers both endpoints."""
    people = [
        _person("P1", "Jakob", "Moosbeck", sources=[_REL_URL]),
        _person("P2", "Adele", "Farnwald", sources=[_REL_URL]),
    ]
    relationship = {
        "type": "sibling",
        "person_a": "P1",
        "person_b": "P2",
        "evidence": {"document_url": _REL_URL},
    }
    index_path = _write_export(
        tmp_path, people, {_REL_URL: {"text": _REL_TEXT}}, [relationship],
        schema_version=2,
    )
    _write_kinship(index_path, [
        ("P1", "Jakob", "Moosbeck", "1", "blood"),
        ("P2", "Adele", "Farnwald", "1", "blood"),
    ])
    cache_dir = tmp_path / ".odessa_cache"
    _write_cache(cache_dir, [("War Records", [_REL_URL])])

    report = _COVERAGE.build_report(
        index_path, cache_dir=cache_dir, statement_mode=True,
    )

    assert report["mode"] == "statement"
    assert report["totals"]["records"] == 2
    assert report["totals"]["covered"] == 2
    assert report["totals"]["uncovered"] == 0


def test_statement_mode_ignores_malformed_and_empty_statement_entries(tmp_path):
    """A non-object statement, or one with an empty ``document_url``,
    contributes nothing -- parser reach never counts an unusable claim."""
    people = [_person(
        "P1", "Jakob", "Moosbeck",
        sources=[_SECOND_URL],
        statements=[
            "not a statement object",
            {"field": "birth_year", "document_url": ""},
            {"field": "birth_year", "value": "1851",
             "document_url": _SECOND_URL},
        ],
    )]
    index_path = _write_export(
        tmp_path, people, {_SECOND_URL: {"text": _SECOND_TEXT}}, schema_version=2,
    )
    _write_kinship(index_path, [("P1", "Jakob", "Moosbeck", "1", "blood")])
    cache_dir = tmp_path / ".odessa_cache"
    _write_cache(cache_dir, [("Census Records", [_SECOND_URL])])

    report = _COVERAGE.build_report(
        index_path, cache_dir=cache_dir, statement_mode=True,
    )

    # One record (P1/_SECOND_URL) and exactly one usable statement.
    assert report["totals"]["records"] == 1
    assert report["totals"]["covered"] == 1
    assert report["totals"]["uncovered"] == 0


def test_schema_1_export_has_no_statement_reach_in_statement_mode(tmp_path):
    """Honest absence: a schema-1 export records no statements, so statement
    mode reports parser reach as 0 rather than reusing the winner's facts."""
    people = [_person(
        "P1", "Jakob", "Moosbeck",
        facts=[{"field": "birth_year", "value": "1850",
                "document_url": _SECOND_URL}],
        sources=[_SECOND_URL],
    )]
    index_path = _write_export(
        tmp_path, people, {_SECOND_URL: {"text": _SECOND_TEXT}},
    )
    _write_kinship(index_path, [("P1", "Jakob", "Moosbeck", "1", "blood")])
    cache_dir = tmp_path / ".odessa_cache"
    _write_cache(cache_dir, [("Census Records", [_SECOND_URL])])

    winner = _COVERAGE.build_report(index_path, cache_dir=cache_dir)
    statement = _COVERAGE.build_report(
        index_path, cache_dir=cache_dir, statement_mode=True,
    )

    assert winner["totals"]["covered"] == 1
    assert statement["totals"]["covered"] == 0
    assert statement["totals"]["uncovered"] == 1


def test_statement_mode_cli_emits_its_mode_and_totals(tmp_path, capsys):
    """``--statement-mode`` changes the record it prints and stamps the mode;
    the default run keeps winner mode and its unchanged ``covered``."""
    index_path, cache_dir = _statement_fixture(tmp_path)
    base = ["--index", str(index_path), "--cache-dir", str(cache_dir), "--json"]

    assert _COVERAGE.main(base) == 0
    winner = json.loads(capsys.readouterr().out)
    assert winner["mode"] == "winner"
    assert winner["totals"]["covered"] == 1
    assert winner["totals"]["uncovered"] == 1

    assert _COVERAGE.main(base + ["--statement-mode"]) == 0
    statement = json.loads(capsys.readouterr().out)
    assert statement["mode"] == "statement"
    assert statement["totals"]["records"] == winner["totals"]["records"]
    assert statement["totals"]["covered"] == 2
    assert statement["totals"]["uncovered"] == 0

    # Text mode names the mode too, and stays name-free.
    assert _COVERAGE.main([
        "--index", str(index_path), "--cache-dir", str(cache_dir),
        "--statement-mode",
    ]) == 0
    out = capsys.readouterr().out
    assert "statement mode" in out
    for name in _NAMES:
        assert name not in out


def test_compare_rejects_a_cross_mode_baseline(tmp_path, capsys):
    """A winner baseline cannot be compared with a statement run (or the
    reverse): the definition changed, so the delta would be fiction."""
    index_path, cache_dir = _statement_fixture(tmp_path)
    base = ["--index", str(index_path), "--cache-dir", str(cache_dir), "--json"]

    assert _COVERAGE.main(base) == 0
    winner_baseline = _write_baseline(
        tmp_path, json.loads(capsys.readouterr().out), name="winner.json",
    )
    assert _COVERAGE.main(
        base + ["--statement-mode", "--compare", str(winner_baseline)]
    ) == _COVERAGE.EXIT_INPUT_ERROR == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "mode" in captured.err and "'winner'" in captured.err
    assert len(captured.err.strip().splitlines()) == 1

    assert _COVERAGE.main(base + ["--statement-mode"]) == 0
    statement_baseline = _write_baseline(
        tmp_path, json.loads(capsys.readouterr().out), name="statement.json",
    )
    assert _COVERAGE.main(
        base + ["--compare", str(statement_baseline)]
    ) == _COVERAGE.EXIT_INPUT_ERROR
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "mode" in captured.err and "'statement'" in captured.err
    assert len(captured.err.strip().splitlines()) == 1


def test_statement_mode_compare_with_its_own_baseline_reports_zero(tmp_path, capsys):
    """Same-mode comparison still works: statement baseline, statement run,
    zero delta -- the mode gate does not disable comparison."""
    index_path, cache_dir = _statement_fixture(tmp_path)
    base = [
        "--index", str(index_path), "--cache-dir", str(cache_dir),
        "--json", "--statement-mode",
    ]

    assert _COVERAGE.main(base) == 0
    baseline_path = _write_baseline(tmp_path, json.loads(capsys.readouterr().out))

    assert _COVERAGE.main(base + ["--compare", str(baseline_path)]) == 0
    record = json.loads(capsys.readouterr().out)

    assert record["mode"] == "statement"
    assert record["totals"]["covered"] == 2
    for key in ("records", "covered", "uncovered"):
        assert record["baseline_delta"]["totals"][key] == {
            "before": record["totals"][key],
            "after": record["totals"][key],
            "delta": 0,
        }


def test_baseline_without_a_mode_key_reads_as_winner(tmp_path, capsys):
    """``mode`` is additive: a baseline saved before statement mode carries
    none and compares as the winner-mode record it is."""
    index_path, cache_dir = _statement_fixture(tmp_path)
    base = ["--index", str(index_path), "--cache-dir", str(cache_dir), "--json"]

    assert _COVERAGE.main(base) == 0
    legacy = json.loads(capsys.readouterr().out)
    del legacy["mode"]
    legacy_path = _write_baseline(tmp_path, legacy)

    assert _COVERAGE.main(base + ["--compare", str(legacy_path)]) == 0
    record = json.loads(capsys.readouterr().out)
    assert record["mode"] == "winner"
    assert record["baseline_delta"]["totals"]["covered"]["delta"] == 0

    # The same legacy baseline is still refused against a statement run.
    assert _COVERAGE.main(
        base + ["--statement-mode", "--compare", str(legacy_path)]
    ) == 2
    err = capsys.readouterr().err
    assert "mode" in err
    assert len(err.strip().splitlines()) == 1


def test_baseline_with_an_unknown_mode_exits_two(tmp_path, capsys):
    """A ``mode`` outside the two coverage modes is a foreign record, not a
    guessable one."""
    index_path, cache_dir = _statement_fixture(tmp_path)
    base = ["--index", str(index_path), "--cache-dir", str(cache_dir), "--json"]

    assert _COVERAGE.main(base) == 0
    record = json.loads(capsys.readouterr().out)
    record["mode"] = "parser"
    baseline_path = _write_baseline(tmp_path, record)

    assert _COVERAGE.main(base + ["--compare", str(baseline_path)]) == 2
    err = capsys.readouterr().err
    assert "is not a coverage mode" in err
    assert len(err.strip().splitlines()) == 1


def test_non_blood_person_name_match_is_not_a_record(tmp_path):
    """The kinship CSV's strict definition is binding: ``self``/blank degree
    rows contribute no record even when the name is in the document."""
    index_path, cache_dir = _main_fixture(tmp_path)
    report = _COVERAGE.build_report(index_path, cache_dir=cache_dir)

    assert report["corpus"]["blood_relatives"] == 2
    assert report["corpus"]["kinship_rows"] == 3
    # P3 (Emil Kessler, self/blank degree) appears in the war document but
    # never becomes a record: War Records counts only P2's one record.
    assert report["per_category"]["War Records"]["records"] == 1


def test_bessarabian_only_document_is_excluded(tmp_path):
    people = [_person("P1", "Jakob", "Moosbeck")]
    index_path = _write_export(tmp_path, people, {_BESS_URL: {"text": _BESS_TEXT}})
    _write_kinship(index_path, [("P1", "Jakob", "Moosbeck", "1", "blood")])
    cache_dir = tmp_path / ".odessa_cache"
    _write_cache(cache_dir, [("Bessarabian Collection", [_BESS_URL])])

    report = _COVERAGE.build_report(index_path, cache_dir=cache_dir)

    assert report["corpus"]["documents_excluded_bessarabian"] == 1
    assert report["totals"]["records"] == 0
    assert report["per_category"] == {}


# ---------------------------------------------------------------------------
# Missing source URL
# ---------------------------------------------------------------------------


def test_missing_source_url_absent_from_the_export_store_is_listed(tmp_path):
    """A blood relative's source URL with no readable stored text is a record,
    a missing-source URL, and explicitly absent from the export store."""
    index_path, cache_dir = _main_fixture(tmp_path)
    report = _COVERAGE.build_report(index_path, cache_dir=cache_dir)

    assert report["missing_source_urls"] == [_SHIP_URL]
    assert _SHIP_URL in report["source_urls_not_in_index"]
    assert report["totals"]["source_records_without_text"] == 1
    assert report["totals"]["records_without_stored_document"] == 1
    assert report["per_category"]["Ship and Immigration"]["records"] == 1
    assert report["per_format"]["UNKNOWN"]["records"] == 1


# ---------------------------------------------------------------------------
# Deterministic aggregation
# ---------------------------------------------------------------------------


def test_per_category_and_format_aggregation_is_deterministic(tmp_path):
    index_path, cache_dir = _main_fixture(tmp_path)
    first = _COVERAGE.build_report(index_path, cache_dir=cache_dir)
    second = _COVERAGE.build_report(index_path, cache_dir=cache_dir)

    assert first == second
    assert _COVERAGE.render_text(first) == _COVERAGE.render_text(second)

    # Categories sorted; formats in the audit's fixed canonical order.
    assert list(first["per_category"]) == [
        "Ship and Immigration", "St. Petersburg Archives", "War Records",
    ]
    assert list(first["per_format"]) == ["PROSE", "UNKNOWN"]
    assert first["per_format"]["PROSE"]["documents"] == 2
    assert first["per_format"]["PROSE"]["records"] == 2
    assert first["per_format"]["PROSE"]["covered"] == 1
    assert first["per_format"]["PROSE"]["uncovered"] == 1
    assert first["per_format"]["UNKNOWN"]["documents"] == 1
    assert first["per_format"]["UNKNOWN"]["uncovered"] == 1


# ---------------------------------------------------------------------------
# INV-05: name-free output
# ---------------------------------------------------------------------------

_NAMES = (
    "Jakob", "Moosbeck", "Adele", "Farnwald", "Emil", "Kessler",
    "Lydia", "Achterberg",
)


def test_rendered_output_carries_no_person_names_or_row_text(tmp_path):
    index_path, cache_dir = _main_fixture(tmp_path)
    report = _COVERAGE.build_report(index_path, cache_dir=cache_dir)

    text = _COVERAGE.render_text(report)
    payload = json.dumps(report)

    for name in _NAMES:
        assert name not in text
        assert name not in payload
    assert _ROW_TEXT_FRAGMENT not in text
    assert _LATE_NAME_FRAGMENT not in text
    assert str(tmp_path) not in text, "input paths must never be printed"


# ---------------------------------------------------------------------------
# Absent / broken corpus
# ---------------------------------------------------------------------------


def test_absent_corpus_exits_zero_with_an_explicit_message(tmp_path, capsys):
    exit_code = _COVERAGE.main([
        "--index", str(tmp_path / "missing_review.json"),
        "--cache-dir", str(tmp_path / ".odessa_cache"),
    ])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.out.startswith(_COVERAGE.SUMMARY_PREFIX)
    assert "review export not found" in captured.out
    assert captured.err == ""


def test_missing_kinship_csv_exits_zero_with_an_explicit_message(tmp_path, capsys):
    index_path = _write_export(tmp_path, [], {})
    cache_dir = tmp_path / ".odessa_cache"
    cache_dir.mkdir()

    exit_code = _COVERAGE.main([
        "--index", str(index_path), "--cache-dir", str(cache_dir),
    ])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert "kinship classification not found" in captured.out


def test_corrupt_review_index_exits_two(tmp_path, capsys):
    index_path = tmp_path / "Corpus_review.json"
    index_path.write_text("{not json", encoding="utf-8")
    _COVERAGE.sibling_kinship_csv(index_path).write_text(
        "id,degree,kinship_type\n", encoding="utf-8",
    )
    cache_dir = tmp_path / ".odessa_cache"
    cache_dir.mkdir()

    exit_code = _COVERAGE.main([
        "--index", str(index_path), "--cache-dir", str(cache_dir),
    ])
    captured = capsys.readouterr()

    assert exit_code == 2
    assert "cannot read review inputs" in captured.err
    assert captured.out == ""


def test_kinship_csv_without_required_columns_exits_two(tmp_path, capsys):
    index_path = _write_export(tmp_path, [], {})
    _COVERAGE.sibling_kinship_csv(index_path).write_text(
        "id,given\nP1,Jakob\n", encoding="utf-8",
    )
    cache_dir = tmp_path / ".odessa_cache"
    cache_dir.mkdir()

    exit_code = _COVERAGE.main([
        "--index", str(index_path), "--cache-dir", str(cache_dir),
    ])
    captured = capsys.readouterr()

    assert exit_code == 2
    assert "cannot read review inputs" in captured.err


def test_json_mode_emits_the_same_name_free_record(tmp_path, capsys):
    index_path, cache_dir = _main_fixture(tmp_path)

    exit_code = _COVERAGE.main([
        "--index", str(index_path), "--cache-dir", str(cache_dir), "--json",
    ])
    captured = capsys.readouterr()

    assert exit_code == 0
    record = json.loads(captured.out)
    assert record["schema_version"] == _COVERAGE.SCHEMA_VERSION
    assert record["totals"]["records"] == 3
    assert record["missing_source_urls"] == [_SHIP_URL]
    for name in _NAMES:
        assert name not in captured.out


# ---------------------------------------------------------------------------
# Baseline comparison (--compare)
# ---------------------------------------------------------------------------


def _write_baseline(root: Path, record: dict, name: str = "baseline.json") -> Path:
    path = root / name
    path.write_text(json.dumps(record), encoding="utf-8")
    return path


def _copy_record(record: dict) -> dict:
    """An independent deep copy -- a test must never mutate the built report."""
    return json.loads(json.dumps(record))


def test_compare_with_its_own_saved_baseline_reports_a_zero_delta(tmp_path, capsys):
    """The round trip a baseline tool exists for: save ``--json``, feed it back
    to ``--compare``, get zeros -- and the record's schema stays the contract."""
    index_path, cache_dir = _main_fixture(tmp_path)
    base_args = ["--index", str(index_path), "--cache-dir", str(cache_dir)]

    assert _COVERAGE.main(base_args + ["--json"]) == 0
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text(capsys.readouterr().out, encoding="utf-8")

    assert _COVERAGE.main(base_args + ["--json", "--compare", str(baseline_path)]) == 0
    record = json.loads(capsys.readouterr().out)

    delta = record["baseline_delta"]
    assert record["schema_version"] == _COVERAGE.SCHEMA_VERSION
    assert delta["baseline_schema_version"] == _COVERAGE.SCHEMA_VERSION
    for key in ("records", "covered", "uncovered"):
        assert delta["totals"][key] == {
            "before": record["totals"][key],
            "after": record["totals"][key],
            "delta": 0,
        }
    for group in delta["per_category"].values():
        assert all(
            group[key]["delta"] == 0
            for key in ("records", "covered", "uncovered")
        )
    assert delta["missing_source_urls"] == {
        "added": [], "removed": [], "unchanged": [_SHIP_URL],
    }
    assert all(row["delta"] == 0 for row in delta["refusals"].values())


def test_compare_reports_covered_and_uncovered_deltas(tmp_path, capsys):
    """A baseline whose coverage moved must print the signed movement, and a
    JSON comparison must keep the current record alongside the delta."""
    index_path, cache_dir = _main_fixture(tmp_path)
    current = _COVERAGE.build_report(index_path, cache_dir=cache_dir)
    baseline = _copy_record(current)
    baseline["totals"]["records"] = 1
    baseline["totals"]["covered"] = 0
    baseline["totals"]["uncovered"] = 1
    baseline["per_category"] = {
        "War Records": {"records": 0, "covered": 0, "uncovered": 0},
    }
    baseline["refusals"] = {"no-name-column": 4, "parsed-ok": 3}
    baseline["missing_source_urls"] = [_SHIP_URL, "https://example.invalid/old/lost.txt"]
    baseline_path = _write_baseline(tmp_path, baseline)

    assert _COVERAGE.main([
        "--index", str(index_path), "--cache-dir", str(cache_dir),
        "--json", "--compare", str(baseline_path),
    ]) == 0
    record = json.loads(capsys.readouterr().out)

    delta = record["baseline_delta"]
    assert record["totals"]["records"] == 3, "the current record must survive"
    assert delta["totals"]["records"] == {"before": 1, "after": 3, "delta": 2}
    assert delta["totals"]["covered"] == {"before": 0, "after": 1, "delta": 1}
    assert delta["totals"]["uncovered"] == {"before": 1, "after": 2, "delta": 1}
    assert delta["per_category"]["War Records"] == {
        "records": {"before": 0, "after": 1, "delta": 1},
        "covered": {"before": 0, "after": 0, "delta": 0},
        "uncovered": {"before": 0, "after": 1, "delta": 1},
    }
    assert delta["refusals"] == {
        "no-name-column": {"before": 4, "after": 0, "delta": -4},
        "parsed-ok": {"before": 3, "after": 0, "delta": -3},
    }
    assert delta["missing_source_urls"] == {
        "added": [],
        "removed": ["https://example.invalid/old/lost.txt"],
        "unchanged": [_SHIP_URL],
    }


def test_compare_text_prints_the_report_then_the_delta(tmp_path, capsys):
    """``--compare`` extends the standing report, it does not replace it: the
    per-category/per-format tables stay and the delta follows them."""
    index_path, cache_dir = _main_fixture(tmp_path)
    current = _COVERAGE.build_report(index_path, cache_dir=cache_dir)
    baseline = _copy_record(current)
    baseline["totals"]["covered"] = 4
    baseline["totals"]["uncovered"] = 4
    baseline["refusals"] = {"no-name-column": 2}
    baseline["missing_source_urls"] = ["https://example.invalid/gone.txt", _SHIP_URL]
    baseline_path = _write_baseline(tmp_path, baseline)

    assert _COVERAGE.main([
        "--index", str(index_path), "--cache-dir", str(cache_dir),
        "--compare", str(baseline_path),
    ]) == 0
    out = capsys.readouterr().out

    assert "Per category" in out and "Per format" in out
    assert "Delta vs baseline" in out
    assert "covered: 4 -> 1 (-3)" in out
    assert "uncovered: 4 -> 2 (-2)" in out
    assert "no-name-column: 2 -> 0 (-2)" in out
    assert "removed: 1" in out
    assert "https://example.invalid/gone.txt" in out
    assert "added: 0" in out
    assert "unchanged: 1" in out


def test_compare_output_never_echoes_the_baseline_path(tmp_path, capsys):
    """INV-05: an export filename can carry a person's name, so the delta body
    must not print where it was read from -- in text or JSON mode."""
    index_path, cache_dir = _main_fixture(tmp_path)
    current = _COVERAGE.build_report(index_path, cache_dir=cache_dir)
    baseline_path = _write_baseline(tmp_path, _copy_record(current), name="AchterWoltdamm_baseline.json")

    for extra in ([], ["--json"]):
        assert _COVERAGE.main([
            "--index", str(index_path), "--cache-dir", str(cache_dir),
            "--compare", str(baseline_path), *extra,
        ]) == 0
        out = capsys.readouterr().out
        assert "Achterberg" not in out
        assert str(baseline_path) not in out
        for name in _NAMES:
            assert name not in out


def test_delta_is_deterministic(tmp_path):
    index_path, cache_dir = _main_fixture(tmp_path)
    current = _COVERAGE.build_report(index_path, cache_dir=cache_dir)
    baseline = _copy_record(current)
    baseline["refusals"] = {"no-rows": 1, "no-name-column": 1}
    baseline["missing_source_urls"] = [_SHIP_URL, "https://example.invalid/b.txt",
                                       "https://example.invalid/a.txt"]
    baseline["per_category"]["Zeta Records"] = {
        "records": 2, "covered": 0, "uncovered": 2,
    }

    first = _COVERAGE.compute_delta(baseline, current)
    second = _COVERAGE.compute_delta(baseline, current)

    assert first == second
    assert _COVERAGE.render_delta(first) == _COVERAGE.render_delta(second)
    assert list(first["refusals"]) == ["no-name-column", "no-rows"]
    assert list(first["per_category"]) == [
        "Ship and Immigration", "St. Petersburg Archives", "War Records",
        "Zeta Records",
    ]
    assert first["missing_source_urls"]["removed"] == [
        "https://example.invalid/a.txt", "https://example.invalid/b.txt",
    ]


@pytest.mark.parametrize(
    "record_factory, expected",
    [
        (lambda current: {key: current[key] for key in ("schema_version", "refusals",
                                                       "missing_source_urls")},
         "missing totals"),
        (lambda current: dict(_copy_record(current), refusals=[]),
         "refusals is not a JSON object"),
        (lambda current: dict(_copy_record(current), missing_source_urls=[1]),
         "missing_source_urls is not a list of URL strings"),
        (lambda current: dict(_copy_record(current), totals=[]),
         "totals is not a JSON object"),
        (lambda current: dict(_copy_record(current),
                              totals=dict(current["totals"], covered="many")),
         "totals['covered'] is not a non-negative integer"),
        (lambda current: dict(_copy_record(current), refusals={"no-rows": -1}),
         "refusals['no-rows'] is not a non-negative integer"),
        (lambda current: dict(_copy_record(current),
                              per_category={"War Records": {"covered": "many"}}),
         "per_category['War Records']['covered'] is not a non-negative integer"),
        (lambda current: dict(_copy_record(current), per_category={"War Records": []}),
         "per_category['War Records'] is not a JSON object"),
    ],
)
def test_malformed_baseline_exits_two_naming_the_file(
    tmp_path, capsys, record_factory, expected,
):
    """A baseline that cannot be trusted fails closed instead of printing a
    fabricated delta; the one stderr line names the file."""
    index_path, cache_dir = _main_fixture(tmp_path)
    current = _COVERAGE.build_report(index_path, cache_dir=cache_dir)
    baseline_path = _write_baseline(tmp_path, record_factory(current))

    exit_code = _COVERAGE.main([
        "--index", str(index_path), "--cache-dir", str(cache_dir),
        "--compare", str(baseline_path),
    ])
    captured = capsys.readouterr()

    assert exit_code == _COVERAGE.EXIT_INPUT_ERROR == 2
    assert captured.out == "", "no report may be printed before the baseline is trusted"
    assert expected in captured.err
    assert str(baseline_path) in captured.err
    assert len(captured.err.strip().splitlines()) == 1


def test_baseline_with_a_foreign_schema_exits_two(tmp_path, capsys):
    """The schema version is the comparison contract: a future record is not
    silently read with this script's key semantics."""
    index_path, cache_dir = _main_fixture(tmp_path)
    current = _COVERAGE.build_report(index_path, cache_dir=cache_dir)
    baseline_path = _write_baseline(
        tmp_path, dict(_copy_record(current), schema_version=_COVERAGE.SCHEMA_VERSION + 1),
    )

    assert _COVERAGE.main([
        "--index", str(index_path), "--cache-dir", str(cache_dir),
        "--compare", str(baseline_path),
    ]) == 2
    err = capsys.readouterr().err

    assert "schema_version" in err
    assert str(baseline_path) in err
    assert len(err.strip().splitlines()) == 1


def test_absent_baseline_file_exits_two(tmp_path, capsys):
    index_path, cache_dir = _main_fixture(tmp_path)
    missing = tmp_path / "never_written.json"

    assert _COVERAGE.main([
        "--index", str(index_path), "--cache-dir", str(cache_dir),
        "--compare", str(missing),
    ]) == 2
    err = capsys.readouterr().err

    assert "baseline cannot be read" in err
    assert str(missing) in err


def test_corrupt_baseline_json_exits_two_naming_the_file(tmp_path, capsys):
    index_path, cache_dir = _main_fixture(tmp_path)
    baseline_path = tmp_path / "baseline.json"
    baseline_path.write_text("{not json", encoding="utf-8")

    assert _COVERAGE.main([
        "--index", str(index_path), "--cache-dir", str(cache_dir),
        "--compare", str(baseline_path),
    ]) == 2
    err = capsys.readouterr().err

    assert "corrupt baseline JSON" in err
    assert str(baseline_path) in err


def test_compare_with_an_absent_corpus_still_exits_zero(tmp_path, capsys):
    """An absent corpus is not an error (that is the documented contract), and
    it must not print a delta against nothing."""
    index_path, cache_dir = _main_fixture(tmp_path)
    current = _COVERAGE.build_report(index_path, cache_dir=cache_dir)
    baseline_path = _write_baseline(tmp_path, _copy_record(current))

    exit_code = _COVERAGE.main([
        "--index", str(tmp_path / "missing_review.json"),
        "--cache-dir", str(cache_dir),
        "--compare", str(baseline_path),
    ])
    captured = capsys.readouterr()

    assert exit_code == 0
    assert captured.out.startswith(_COVERAGE.SUMMARY_PREFIX)
    assert "Delta vs baseline" not in captured.out


# ---------------------------------------------------------------------------
# Error diagnostics name the file, on one line
# ---------------------------------------------------------------------------


def test_unreadable_input_errors_name_the_file_on_one_line(tmp_path, capsys):
    """Every exit-2 path is one stderr line that names the offending file --
    the operator-facing diagnostic the plan requires."""
    index_path = tmp_path / "Corpus_review.json"
    index_path.write_text("{not json", encoding="utf-8")
    _COVERAGE.sibling_kinship_csv(index_path).write_text(
        "id,degree,kinship_type\n", encoding="utf-8",
    )
    cache_dir = tmp_path / ".odessa_cache"
    cache_dir.mkdir()

    assert _COVERAGE.main([
        "--index", str(index_path), "--cache-dir", str(cache_dir),
    ]) == 2
    err = capsys.readouterr().err

    assert "Corpus_review.json" in err
    assert len(err.strip().splitlines()) == 1

    index_path.write_text(json.dumps({
        "schema_version": 1, "subject": {}, "documents_dir": "Corpus_review_documents",
        "people": [], "relationships": [], "marriages": [], "documents": [],
    }), encoding="utf-8")
    _COVERAGE.sibling_kinship_csv(index_path).write_text(
        "id,given\nP1,Jakob\n", encoding="utf-8",
    )
    assert _COVERAGE.main([
        "--index", str(index_path), "--cache-dir", str(cache_dir),
    ]) == 2
    err = capsys.readouterr().err

    assert _COVERAGE.sibling_kinship_csv(index_path).name in err
    assert len(err.strip().splitlines()) == 1


# ---------------------------------------------------------------------------
# Stable schema
# ---------------------------------------------------------------------------


def test_report_record_schema_is_stable(tmp_path):
    """``--compare`` reads this shape, so the top-level keys and the totals
    keys are part of the contract -- not incidental to the current renderer."""
    index_path, cache_dir = _main_fixture(tmp_path)
    report = _COVERAGE.build_report(index_path, cache_dir=cache_dir)

    assert report["schema_version"] == 1
    assert set(report) == {
        "schema_version", "mode", "corpus", "totals", "per_category",
        "per_format", "refusals", "missing_source_urls",
        "source_urls_not_in_index",
    }
    assert set(report["totals"]) == {
        "records", "name_matches", "source_records_without_text", "covered",
        "uncovered", "uncovered_with_stored_document",
        "uncovered_without_stored_document", "records_without_stored_document",
    }
    # No timestamp, no date: the body is reproducible across runs.
    payload = _COVERAGE.render_text(report) + json.dumps(report)
    assert not re.search(r"\d{4}-\d{2}-\d{2}", payload)


# ---------------------------------------------------------------------------
# Read-only contract
# ---------------------------------------------------------------------------


def test_audit_writes_nothing(tmp_path):
    index_path, cache_dir = _main_fixture(tmp_path)
    before = _tree_snapshot(tmp_path)

    _COVERAGE.build_report(index_path, cache_dir=cache_dir)

    assert _tree_snapshot(tmp_path) == before
