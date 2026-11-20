"""Tests for scripts/non_bessarabian_yield_census.py -- the offline, name-free
parser-yield census (the F1 follow-up of M054/docs section 55).

The census asks a different question from the coverage audit: not "which
(strict blood relative, document) pairs did the crawl cover" but "what can the
registered parsers attribute on the stored corpus, per format".  These tests
pin that contract with the same hand-built synthetic corpora the coverage
tests use: a review index plus its documents store, the sibling kinship CSV,
and a warm response cache.  Nothing here reads ``odessa_results/`` or
``.odessa_cache``; every URL uses ``example.invalid`` and every name comes
from the committed synthetic fixtures (INV-05).

The load-bearing assertions:

* a parsed row attributes its own person only -- the census pairs a person
  with a document when the production identity matches a record name, never
  by mere co-occurrence in the text;
* the blood subset is the strict kinship set (non-empty degree, type != self);
* the export contrast separates a citation from an attribution: a fact may
  cite a document with no matching row for its person (prose path), so
  ``export_only`` is nonzero and the census never claims that pair;
* a refused document counts its named refusal and attributes nothing;
* a candidates-only format (SPOUSE) is measured through the candidate
  counters: candidates and candidate pairs are counted, facts stay zero, and
  the document still counts as an attributable pair;
* Bessarabian-only documents are out of scope and formats without a
  registered parser are reported separately, not silently dropped;
* the report and the ``--json`` record are deterministic across builds and
  carry no person name, no row text and no path;
* the census writes nothing (read-only tree);
* an absent corpus exits 0 with one explicit line, a broken input exits 2.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from tests.test_non_bessarabian_coverage import (
    _person,
    _tree_snapshot,
    _write_cache,
    _write_export,
    _write_kinship,
)


def _load_census_module():
    """Load scripts/non_bessarabian_yield_census.py from its repo path --
    scripts/ is not an importable package for module-by-path loading, and the
    runner preamble only covers the repo root."""
    path = Path(__file__).parent.parent / "scripts" / "non_bessarabian_yield_census.py"
    spec = importlib.util.spec_from_file_location("non_bessarabian_yield_census", path)
    assert spec is not None and spec.loader is not None, (
        "the yield census must stay importable from scripts/"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_CENSUS = _load_census_module()

# ---------------------------------------------------------------------------
# Synthetic corpus (committed parser fixtures; example.invalid URLs)
# ---------------------------------------------------------------------------

_EWZ_URL = "https://example.invalid/war/ewz/link/ewzms999.txt"
_GEDLIST_URL = "https://example.invalid/collections/gedlist/village.txt"
_CEM_URL = "https://example.invalid/collections/cemetery/listing.txt"
_PROSE_URL = "https://example.invalid/collections/family/history.txt"
_BESS_URL = "https://example.invalid/collections/bess/family_sheet.txt"

_PROSE_TEXT = "A prose history naming Anna Mustermann with no table at all.\n"
_BESS_TEXT = "A Bessarabian family sheet naming Anna Mustermann.\n"

#: Names that must never reach the report (the fixtures' own synthetic names).
_NAME_TOKENS = ("Mustermann", "Mueller", "Weber", "Ehrenhold")


def _build(root: Path) -> tuple[Path, Path, Path]:
    """Write one corpus: two parser documents, one prose page, one excluded
    Bessarabian page, four people -- two attributable and blood, one
    attributable and not blood, one blood with no row in any document."""
    from tests.test_non_bessarabian_ewz import EWZ_TEXT
    from tests.test_non_bessarabian_gedlist import GEDLIST_TEXT

    people = [
        _person(
            "P1", "Anna", "Mustermann",
            facts=[{"field": "birth_year", "value": "1807",
                    "document_url": _GEDLIST_URL}],
        ),
        _person("P2", "Johann", "Mueller"),
        _person("P3", "Maria", "Weber"),
        _person(
            "P4", "Georg", "Ehrenhold",
            facts=[{"field": "birth_year", "value": "1901",
                    "document_url": _GEDLIST_URL}],
        ),
    ]
    documents = {
        _EWZ_URL: {"text": EWZ_TEXT},
        _GEDLIST_URL: {"text": GEDLIST_TEXT},
        _PROSE_URL: {"text": _PROSE_TEXT},
        _BESS_URL: {"text": _BESS_TEXT},
    }
    index_path = _write_export(root, people, documents)
    kinship_path = _write_kinship(index_path, [
        ("P1", "Anna", "Mustermann", "1", "blood"),
        ("P2", "Johann", "Mueller", "", "self"),
        ("P3", "Maria", "Weber", "2", "blood"),
        ("P4", "Georg", "Ehrenhold", "3", "blood"),
    ])
    cache_dir = root / ".odessa_cache"
    _write_cache(cache_dir, [
        ("War Records", [_EWZ_URL]),
        ("Gedlist Files", [_GEDLIST_URL]),
        ("Family Histories", [_PROSE_URL]),
        ("Bessarabian Collection", [_BESS_URL]),
    ])
    return index_path, kinship_path, cache_dir


def _census(root: Path) -> dict:
    index_path, _, cache_dir = _build(root)
    return _CENSUS.build_census(index_path, cache_dir=cache_dir)


# ---------------------------------------------------------------------------
# Attribution
# ---------------------------------------------------------------------------


def test_parsed_rows_attribute_their_own_person_only(tmp_path):
    """Three of four people have a row in each six-row document; the fourth
    has a birth fact citing the document but no row, and is not a pair."""
    report = _census(tmp_path)

    gedlist = report["per_format"]["GEDLIST"]
    assert gedlist["documents"] == 1
    assert gedlist["parsed_documents"] == 1
    assert gedlist["refused_documents"] == 0
    assert gedlist["rows"] == 6
    assert gedlist["attributable_pairs"] == 3
    assert gedlist["attributable_persons"] == 3
    assert gedlist["facts"] == 3

    ewz = report["per_format"]["EWZ"]
    assert (ewz["documents"], ewz["parsed_documents"], ewz["rows"]) == (1, 1, 6)
    assert (ewz["attributable_pairs"], ewz["attributable_persons"]) == (3, 3)


def test_blood_subset_is_the_strict_kinship_set(tmp_path):
    """P1 and P3 are blood, P2 is ``self``; the person with no row (P4) is
    blood but cannot be attributed, so it never reaches the blood counters."""
    report = _census(tmp_path)

    gedlist = report["per_format"]["GEDLIST"]
    assert gedlist["blood_pairs"] == 2
    assert gedlist["blood_persons"] == 2
    assert gedlist["blood_facts"] == 2
    assert report["corpus"]["blood_relatives"] == 3
    assert report["corpus"]["kinship_rows"] == 4


def test_export_contrast_separates_a_citation_from_an_attribution(tmp_path):
    """The export cites the document for P1 (a row exists) and for P4 (no row:
    the prose path).  Only P1's pair is attributable."""
    report = _census(tmp_path)

    gedlist = report["per_format"]["GEDLIST"]
    assert gedlist["export_pairs"] == 2
    assert gedlist["export_attributable_pairs"] == 1
    assert gedlist["export_only_pairs"] == 1
    assert gedlist["census_only_pairs"] == 2  # P2 and P3 were never cited


def test_refused_document_counts_its_named_refusal_and_attributes_nothing(tmp_path):
    """Four CEM rows cannot establish the column geometry: the document is
    refused by name, counted as a document, and contributes no pair."""
    from tests.test_non_bessarabian_cem import CEM_TOO_SHORT_TEXT

    people = [_person("P1", "Anna", "Mustermann")]
    index_path = _write_export(tmp_path, people, {_CEM_URL: {"text": CEM_TOO_SHORT_TEXT}})
    _write_kinship(index_path, [("P1", "Anna", "Mustermann", "1", "blood")])
    cache_dir = tmp_path / ".odessa_cache"
    _write_cache(cache_dir, [("Cemetery Records", [_CEM_URL])])

    report = _CENSUS.build_census(index_path, cache_dir=cache_dir)

    cem = report["per_format"]["CEM"]
    assert cem["documents"] == 1
    assert cem["parsed_documents"] == 0
    assert cem["refused_documents"] == 1
    assert cem["refusals"] == {"cem-columns-unreliable": 1}
    assert cem["attributable_pairs"] == 0
    assert cem["facts"] == 0


def test_a_candidates_only_format_is_measured_through_candidate_counters(tmp_path):
    """SPOUSE emits review candidates, not facts (M055/S02).  Its yield is
    therefore the candidate counters: each subject row is one candidate, the
    pair is still attributable, and the fact totals stay zero -- the census
    must never imply the parser wrote a person fact."""
    from tests.test_non_bessarabian_spouse import SPOUSE_TEXT

    url = "https://example.invalid/ships/link/spouse1.txt"
    people = [
        _person("P1", "Anna", "Mustermann"),
        _person("P2", "Johann", "Mueller"),
        # Appears only in somebody else's spouse cell, never as a row.
        _person("P3", "Magdalena", "Kessler"),
    ]
    index_path = _write_export(tmp_path, people, {url: {"text": SPOUSE_TEXT}})
    _write_kinship(index_path, [
        ("P1", "Anna", "Mustermann", "1", "blood"),
        ("P2", "Johann", "Mueller", "", "self"),
        ("P3", "Magdalena", "Kessler", "2", "blood"),
    ])
    cache_dir = tmp_path / ".odessa_cache"
    _write_cache(cache_dir, [("Ship Records", [url])])

    report = _CENSUS.build_census(index_path, cache_dir=cache_dir)

    spouse = report["per_format"]["SPOUSE"]
    assert spouse["documents"] == 1
    assert spouse["parsed_documents"] == 1
    assert spouse["rows"] == 7
    # Anna's row and Johann's row each state the couple once.
    assert spouse["attributable_pairs"] == 2
    assert spouse["candidate_pairs"] == 2
    assert spouse["candidates"] == 2
    # No person fact is manufactured from a review candidate.
    assert spouse["facts"] == 0
    assert spouse["blood_candidate_pairs"] == 1
    assert spouse["blood_candidates"] == 1
    assert spouse["blood_facts"] == 0

    text = _CENSUS.render_text(report)
    assert "SPOUSE: documents=1" in text
    assert "candidates=2" in text
    for token in _NAME_TOKENS:
        assert token not in text


def test_a_couple_format_attributes_the_partner_the_parser_filed_second(tmp_path):
    """A Sterbhagen couple is symmetric: the block names two people and either may
    be the crawl subject.  The census must therefore see the person the parser
    filed as ``spouse`` too -- grouping on the row's subject cell alone would
    undercount the real Village Compilations yield by half (M055/S03).

    The projection still decides: the partner gets a candidate, the fact
    totals stay zero, and a person the document never names is not a pair."""
    from tests.test_non_bessarabian_Sterbhagen import Sterbhagen_TEXT

    url = "https://example.invalid/villages/link/renz1.txt"
    people = [
        _person("P1", "Anna", "Ahlberg"),
        # Named only as the first block's partner, never as a block subject.
        _person("P2", "Johann", "Brenner"),
        _person("P3", "Georg", "Ehrenhold"),
    ]
    index_path = _write_export(tmp_path, people, {url: {"text": Sterbhagen_TEXT}})
    _write_kinship(index_path, [
        ("P1", "Anna", "Ahlberg", "1", "blood"),
        ("P2", "Johann", "Brenner", "2", "blood"),
        ("P3", "Georg", "Ehrenhold", "", "self"),
    ])
    cache_dir = tmp_path / ".odessa_cache"
    _write_cache(cache_dir, [("Village Compilations", [url])])

    report = _CENSUS.build_census(index_path, cache_dir=cache_dir)

    rens = report["per_format"]["Sterbhagen"]
    assert rens["documents"] == 1
    assert rens["parsed_documents"] == 1
    assert rens["rows"] == 6
    assert rens["attributable_pairs"] == 2
    assert rens["candidate_pairs"] == 2
    assert rens["candidates"] == 2
    assert rens["facts"] == 0
    assert rens["blood_candidates"] == 2
    assert rens["blood_candidate_pairs"] == 2
    assert rens["blood_facts"] == 0

    text = _CENSUS.render_text(report)
    assert "Sterbhagen: documents=1" in text
    for token in _NAME_TOKENS:
        assert token not in text


def test_a_parent_child_format_attributes_both_parents_and_the_child(tmp_path):
    """The glueckbm index is the first format whose rows state a parent-child
    relationship, and its rows name three people (father, mother, child).  The
    census must group a record under *every* name cell it states, or the yield
    would miss the parents the projection does attribute (M055/S04).

    The projection still decides: the child's read yields two parent-child
    candidates, each parent's read yields its own pair, the marriage row
    yields one couple candidate for either endpoint, and the fact totals stay
    zero -- the review-gate contract."""
    from tests.test_non_bessarabian_glueckbm import GLUECKBM_TEXT

    url = "https://example.invalid/stpete/gluc/link/glueckbm.txt"
    people = [
        _person("P1", "Christina", "Mustermann"),   # the child of row 0
        _person("P2", "Johann", "Mustermann"),      # its father
        _person("P3", "Anna", "Mueller"),           # its mother
        _person("P4", "Anna", "Ahlberg"),           # marriage row's bride
        _person("P5", "Georg", "Ehrenhold"),        # named nowhere
    ]
    index_path = _write_export(tmp_path, people, {url: {"text": GLUECKBM_TEXT}})
    _write_kinship(index_path, [
        ("P1", "Christina", "Mustermann", "1", "blood"),
        ("P2", "Johann", "Mustermann", "2", "blood"),
        ("P3", "Anna", "Mueller", "3", "blood"),
        ("P4", "Anna", "Ahlberg", "4", "blood"),
        ("P5", "Georg", "Ehrenhold", "", "self"),
    ])
    cache_dir = tmp_path / ".odessa_cache"
    _write_cache(cache_dir, [("St Petersburg Births", [url])])

    report = _CENSUS.build_census(index_path, cache_dir=cache_dir)

    otherh = report["per_format"]["OTHERH"]
    assert otherh["documents"] == 1
    assert otherh["parsed_documents"] == 1
    assert otherh["rows"] == 6
    # Four attributable persons: child, father, mother, bride.  The stranger
    # gets nothing -- grouping is a filter, the projection decides.
    assert otherh["attributable_pairs"] == 4
    assert otherh["candidate_pairs"] == 4
    assert otherh["candidates"] == 5  # child 2 + father 1 + mother 1 + bride 1
    assert otherh["facts"] == 0
    assert otherh["blood_candidate_pairs"] == 4
    assert otherh["blood_candidates"] == 5
    assert otherh["blood_facts"] == 0
    assert otherh["export_pairs"] == 0

    text = _CENSUS.render_text(report)
    assert "OTHERH: documents=1" in text
    assert "candidates=5" in text
    for token in _NAME_TOKENS:
        assert token not in text


# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------


def test_bessarabian_document_is_out_of_scope(tmp_path):
    report = _census(tmp_path)

    assert report["corpus"]["documents_in_scope"] == 3
    assert report["corpus"]["excluded_as_bessarabian"] == 1
    assert report["corpus"]["documents_without_cache_category"] == 0
    assert report["corpus"]["documents_without_stored_text"] == 0


def test_formats_without_a_parser_are_reported_separately(tmp_path):
    """A prose page is in scope but has no parser, so it is counted under
    ``unparsed_formats`` instead of vanishing from the census."""
    report = _census(tmp_path)

    assert report["unparsed_formats"] == {"PROSE": 1}
    assert report["corpus"]["registered_formats"] == [
        "CEM",
        "EWZ",
        "GEDLIST",
        "OTHERH",
        "Sterbhagen",
        "SPOUSE",
    ]
    assert report["per_format"]["CEM"]["documents"] == 0


# ---------------------------------------------------------------------------
# Output contract
# ---------------------------------------------------------------------------


def test_report_and_json_are_deterministic_and_name_free(tmp_path):
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    first = _census(tmp_path / "one")
    second = _census(tmp_path / "two")

    first_json = json.dumps(first, indent=2, sort_keys=True)
    second_json = json.dumps(second, indent=2, sort_keys=True)
    assert first_json == second_json

    first_text = _CENSUS.render_text(first)
    assert first_text == _CENSUS.render_text(second)

    for payload in (first_json, first_text):
        for token in _NAME_TOKENS:
            assert token not in payload
        assert str(tmp_path) not in payload
        assert "example.invalid" not in payload


def test_json_record_has_the_pinned_schema(tmp_path):
    report = _census(tmp_path)

    assert report["schema_version"] == 2
    assert set(report) == {"schema_version", "corpus", "per_format", "unparsed_formats"}
    assert set(report["per_format"]["EWZ"]) == {
        "documents",
        "parsed_documents",
        "refused_documents",
        "refusals",
        "rows",
        "attributable_pairs",
        "attributable_persons",
        "facts",
        "candidate_pairs",
        "candidates",
        "blood_pairs",
        "blood_persons",
        "blood_facts",
        "blood_candidate_pairs",
        "blood_candidates",
        "export_pairs",
        "export_attributable_pairs",
        "export_only_pairs",
        "census_only_pairs",
    }


def test_census_writes_nothing(tmp_path):
    index_path, _, cache_dir = _build(tmp_path)
    before = _tree_snapshot(tmp_path)
    _CENSUS.build_census(index_path, cache_dir=cache_dir)
    assert _tree_snapshot(tmp_path) == before


# ---------------------------------------------------------------------------
# Exit codes
# ---------------------------------------------------------------------------


def test_absent_corpus_exits_zero_with_one_explicit_line(tmp_path, capsys):
    code = _CENSUS.main([
        "--index", str(tmp_path / "missing_review.json"),
        "--cache-dir", str(tmp_path / "missing_cache"),
    ])
    captured = capsys.readouterr()

    assert code == 0
    assert "no corpus, nothing measured" in captured.out
    assert captured.err == ""


def test_broken_index_exits_two_with_one_stderr_line(tmp_path, capsys):
    index_path = tmp_path / "Corpus_review.json"
    index_path.write_text("{not json", encoding="utf-8")
    (tmp_path / "Corpus_kinship.csv").write_text("", encoding="utf-8")
    cache_dir = tmp_path / ".odessa_cache"
    cache_dir.mkdir()

    code = _CENSUS.main(["--index", str(index_path), "--cache-dir", str(cache_dir)])
    captured = capsys.readouterr()

    assert code == 2
    assert captured.out == ""
    assert captured.err.startswith(_CENSUS.CENSUS_PREFIX)
    assert len(captured.err.strip().splitlines()) == 1
