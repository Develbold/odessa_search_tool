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
    assert spouse["candidate_kinds"] == {
        "spouse": 2,
        "parent-child": 0,
        "marriage": 0,
    }
    # No person fact is manufactured from a review candidate.
    assert spouse["facts"] == 0
    assert spouse["parent_child_facts"] == 0
    assert spouse["marriages"] == 0
    assert spouse["blood_candidate_pairs"] == 1
    assert spouse["blood_candidates"] == 1
    assert spouse["blood_candidate_kinds"] == {
        "spouse": 1,
        "parent-child": 0,
        "marriage": 0,
    }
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
    assert rens["candidate_kinds"] == {
        "spouse": 0,
        "parent-child": 0,
        "marriage": 2,
    }
    assert rens["facts"] == 0
    assert rens["parent_child_facts"] == 0
    assert rens["marriages"] == 0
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
    assert otherh["candidate_kinds"] == {
        "spouse": 0,
        "parent-child": 4,
        "marriage": 1,
    }
    assert otherh["facts"] == 0
    assert otherh["parent_child_facts"] == 0
    assert otherh["marriages"] == 0
    assert otherh["blood_candidate_pairs"] == 4
    assert otherh["blood_candidates"] == 5
    assert otherh["blood_candidate_kinds"] == {
        "spouse": 0,
        "parent-child": 4,
        "marriage": 1,
    }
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
    """Every recognised format now has a registered parser (M071/S06 wired
    PROSE, LAND, WAR and SHIP), so a prose page is counted under its format
    with its named refusal instead of vanishing from the census."""
    report = _census(tmp_path)

    assert report["unparsed_formats"] == {}
    assert report["corpus"]["registered_formats"] == [
        "CEM",
        "EWZ",
        "GEDLIST",
        "LAND",
        "OTHERH",
        "PROSE",
        "Sterbhagen",
        "SHIP",
        "SPOUSE",
        "WAR",
    ]
    prose = report["per_format"]["PROSE"]
    assert prose["documents"] == 1
    assert prose["refused_documents"] == 1
    assert prose["refusals"] == {"prose-layout-unreadable": 1}
    assert report["per_format"]["CEM"]["documents"] == 0


# ---------------------------------------------------------------------------
# Relationship fact counters (schema 3)
# ---------------------------------------------------------------------------


def test_parent_child_and_marriage_facts_are_counted(tmp_path, monkeypatch):
    """The census counts all three projection fact lists, not person facts only.

    No shipped non-Bessarabian format emits a relationship fact today (the
    relationship formats are candidates-only), so the generic projection is
    exercised directly through a stubbed parser: a GEDLIST-format document
    whose rows state a father, a mother and a spouse.  Without the schema-3
    counters those facts would be invisible to the census.
    """
    from odessa_tool.non_bessarabian import (
        DocumentFormat,
        ParsedDocument,
        ParsedRecord,
    )

    records = (
        ParsedRecord(
            row_index=0,
            raw_line="Mustermann, Anna; father Mueller, Johann; mother Weber, Maria",
            name="Mustermann, Anna",
            father="Mueller, Johann",
            mother="Weber, Maria",
            birth_date="1807",
        ),
        ParsedRecord(
            row_index=1,
            raw_line="Mustermann, Anna oo Mueller, Johann 1830",
            name="Mustermann, Anna",
            spouse="Mueller, Johann",
            event_date="1830",
        ),
    )
    parsed = ParsedDocument(
        format=DocumentFormat.GEDLIST,
        parser_version="test",
        records=records,
        document_url=_GEDLIST_URL,
    )
    monkeypatch.setattr(
        "odessa_tool.non_bessarabian.parse_document", lambda text, url: parsed
    )

    people = [_person("P1", "Anna", "Mustermann")]
    index_path = _write_export(tmp_path, people, {_GEDLIST_URL: {"text": "ignored"}})
    _write_kinship(index_path, [("P1", "Anna", "Mustermann", "1", "blood")])
    cache_dir = tmp_path / ".odessa_cache"
    _write_cache(cache_dir, [("Gedlist Files", [_GEDLIST_URL])])

    report = _CENSUS.build_census(index_path, cache_dir=cache_dir)

    gedlist = report["per_format"]["GEDLIST"]
    assert gedlist["documents"] == 1
    assert gedlist["attributable_pairs"] == 1
    assert gedlist["facts"] == 2  # one person fact per matching row
    assert gedlist["parent_child_facts"] == 2  # father and mother edges
    assert gedlist["marriages"] == 1
    assert gedlist["candidates"] == 0
    assert gedlist["blood_facts"] == 2
    assert gedlist["blood_parent_child_facts"] == 2
    assert gedlist["blood_marriages"] == 1

    text = _CENSUS.render_text(report)
    assert "facts=2 pc_facts=2 marriages=1" in text
    for token in _NAME_TOKENS:
        assert token not in text


def test_a_relationship_fact_pair_is_attributable_without_a_person_fact(
    tmp_path, monkeypatch
):
    """The attributable-pair rule counts every fact list, not person facts only."""
    from odessa_tool.non_bessarabian import (
        DocumentFormat,
        ParsedDocument,
        ParsedRecord,
    )

    # The subject is the *child* named by the row (the row's person is the
    # parent), so the projection emits a parent-child fact and no person fact
    # for the subject.
    parsed = ParsedDocument(
        format=DocumentFormat.GEDLIST,
        parser_version="test",
        records=(
            ParsedRecord(
                row_index=0,
                raw_line="Mustermann, Anna; child Mustermann, Christina",
                name="Mustermann, Anna",
                child="Mustermann, Christina",
                birth_date="1830",
            ),
        ),
        document_url=_GEDLIST_URL,
    )
    monkeypatch.setattr(
        "odessa_tool.non_bessarabian.parse_document", lambda text, url: parsed
    )

    people = [_person("P1", "Christina", "Mustermann")]
    index_path = _write_export(tmp_path, people, {_GEDLIST_URL: {"text": "ignored"}})
    _write_kinship(index_path, [("P1", "Christina", "Mustermann", "1", "blood")])
    cache_dir = tmp_path / ".odessa_cache"
    _write_cache(cache_dir, [("Gedlist Files", [_GEDLIST_URL])])

    report = _CENSUS.build_census(index_path, cache_dir=cache_dir)

    gedlist = report["per_format"]["GEDLIST"]
    assert gedlist["facts"] == 0
    assert gedlist["parent_child_facts"] == 1  # parent Anna -> child Christina
    assert gedlist["attributable_pairs"] == 1
    assert gedlist["blood_pairs"] == 1


# ---------------------------------------------------------------------------
# Precision gate (schema 3)
# ---------------------------------------------------------------------------


def _seed_candidate_store(
    path: Path,
    format_value: str,
    *,
    accepted: int = 0,
    rejected: int = 0,
    pending: int = 0,
    kind: str = "marriage",
    role: str = "spouse",
) -> Path:
    """Write a reviewed sample through the real store (synthetic names only)."""
    from odessa_tool.candidate_facts import (
        CandidateFact,
        CandidateStore,
        candidate_stable_id,
    )

    store = CandidateStore(path)
    index = 0
    for status, count in (
        ("accepted", accepted),
        ("rejected", rejected),
        ("pending", pending),
    ):
        for _ in range(count):
            candidate = CandidateFact(
                format=format_value,
                kind=kind,
                role=role,
                subject_name=f"Subject{index} Mustermann",
                relative_name=f"Relative{index} Mueller",
                document_url=f"https://example.invalid/{format_value.lower()}/{index}.txt",
                row_index=index,
                evidence_snippet="synthetic evidence line",
            )
            store.record_candidate(candidate)
            if status != "pending":
                store.set_status(candidate_stable_id(candidate), status)
            index += 1
    return path


def test_missing_candidate_store_is_an_empty_sample_not_an_error(tmp_path):
    """A corpus with no review yet owes every candidate format a sample; no
    format is auto-enabled by default and nothing is invented."""
    report = _census(tmp_path)

    precision = report["precision"]
    assert precision["sample"] == {
        "candidates": 0,
        "accepted": 0,
        "rejected": 0,
        "pending": 0,
        "decided": 0,
        "unrecognised_format_candidates": 0,
        "store_present": False,
    }
    assert precision["auto_enabled_formats"] == []
    assert precision["blocked_formats"] == []
    assert precision["owed_formats"] == []
    # No relationship document in this corpus: nothing to gate.
    assert precision["inapplicable_formats"] == [
        "CEM",
        "EWZ",
        "GEDLIST",
        "LAND",
        "OTHERH",
        "PROSE",
        "Sterbhagen",
        "SHIP",
        "SPOUSE",
        "WAR",
    ]
    assert precision["per_format"]["SPOUSE"]["verdict"] == "not-applicable"
    assert precision["per_format"]["SPOUSE"]["precision"] is None


def test_precision_gate_decides_per_format_and_names_no_person(tmp_path):
    """The reviewed sample's decisions decide auto-enable per format.

    SPOUSE clears the bar (30 accepted); Sterbhagen is measured but below the
    threshold (29/30); OTHERH has too few decisions to decide; CEM emits no
    candidates at all.  Nothing in the report carries a name or a path.
    """
    index_path, _, cache_dir = _build(tmp_path)
    store_path = tmp_path / "reviewed_candidates.jsonl"
    _seed_candidate_store(store_path, "SPOUSE", accepted=30, kind="spouse", role="person")
    _seed_candidate_store(store_path, "Sterbhagen", accepted=29, rejected=1)
    _seed_candidate_store(
        store_path, "OTHERH", accepted=10, kind="parent-child", role="father"
    )

    report = _CENSUS.build_census(
        index_path, cache_dir=cache_dir, candidate_store=store_path
    )
    precision = report["precision"]

    spouse = precision["per_format"]["SPOUSE"]
    assert (spouse["candidates"], spouse["decided"]) == (30, 30)
    assert spouse["precision"] == 1.0
    assert (spouse["verdict"], spouse["reason"]) == ("yes", "meets-threshold")

    rens = precision["per_format"]["Sterbhagen"]
    assert (rens["decided"], rens["precision"]) == (30, 29 / 30)
    assert (rens["verdict"], rens["reason"]) == ("no", "below-threshold")

    otherh = precision["per_format"]["OTHERH"]
    assert (otherh["decided"], otherh["precision"]) == (10, 1.0)
    assert (otherh["verdict"], otherh["reason"]) == ("owed", "too-few-decisions")

    assert precision["per_format"]["CEM"]["verdict"] == "not-applicable"
    assert precision["auto_enabled_formats"] == ["SPOUSE"]
    assert precision["blocked_formats"] == ["Sterbhagen"]
    assert precision["owed_formats"] == ["OTHERH"]
    assert "CEM" in precision["inapplicable_formats"]

    sample = precision["sample"]
    assert (sample["candidates"], sample["accepted"], sample["rejected"]) == (
        70,
        69,
        1,
    )
    assert sample["store_present"] is True

    text = _CENSUS.render_text(report)
    assert "SPOUSE: candidates=30 accepted=30 rejected=0" in text
    assert "auto-enabled: SPOUSE" in text
    assert "blocked by measured precision: Sterbhagen" in text
    assert "owed a reviewed sample: OTHERH" in text
    for payload in (text, json.dumps(report, indent=2, sort_keys=True)):
        for token in _NAME_TOKENS:
            assert token not in payload
        assert str(tmp_path) not in payload
        assert "example.invalid" not in payload


def test_precision_threshold_boundaries_are_inclusive_and_strict(tmp_path):
    """Exactly at the bar passes; one decision short is owed, one rejection
    in thirty is blocked."""
    index_path, _, cache_dir = _build(tmp_path)

    def verdict_for(**counts) -> tuple[str, str]:
        store_path = tmp_path / f"store_{'_'.join(f'{k}{v}' for k, v in counts.items())}.jsonl"
        _seed_candidate_store(store_path, "SPOUSE", kind="spouse", role="person", **counts)
        report = _CENSUS.build_census(
            index_path, cache_dir=cache_dir, candidate_store=store_path
        )
        entry = report["precision"]["per_format"]["SPOUSE"]
        return entry["verdict"], entry["reason"]

    assert verdict_for(accepted=29) == ("owed", "too-few-decisions")
    assert verdict_for(accepted=30) == ("yes", "meets-threshold")
    # 49/50 is exactly the 0.98 threshold.
    assert verdict_for(accepted=49, rejected=1) == ("yes", "meets-threshold")
    assert verdict_for(accepted=29, rejected=1) == ("no", "below-threshold")


def test_pending_candidates_are_counted_but_do_not_decide(tmp_path):
    """A pending row is queue, not evidence; it never moves precision."""
    index_path, _, cache_dir = _build(tmp_path)
    store_path = tmp_path / "pending_only.jsonl"
    _seed_candidate_store(
        store_path, "SPOUSE", pending=40, kind="spouse", role="person"
    )

    report = _CENSUS.build_census(
        index_path, cache_dir=cache_dir, candidate_store=store_path
    )
    entry = report["precision"]["per_format"]["SPOUSE"]
    assert (entry["candidates"], entry["pending"], entry["decided"]) == (40, 40, 0)
    assert entry["precision"] is None
    assert (entry["verdict"], entry["reason"]) == ("owed", "no-reviewed-sample")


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

    assert report["schema_version"] == 3
    assert set(report) == {
        "schema_version",
        "corpus",
        "per_format",
        "unparsed_formats",
        "precision",
    }
    assert set(report["per_format"]["EWZ"]) == {
        "documents",
        "parsed_documents",
        "refused_documents",
        "refusals",
        "rows",
        "attributable_pairs",
        "attributable_persons",
        "facts",
        "parent_child_facts",
        "marriages",
        "candidate_pairs",
        "candidates",
        "candidate_kinds",
        "blood_pairs",
        "blood_persons",
        "blood_facts",
        "blood_parent_child_facts",
        "blood_marriages",
        "blood_candidate_pairs",
        "blood_candidates",
        "blood_candidate_kinds",
        "export_pairs",
        "export_attributable_pairs",
        "export_only_pairs",
        "census_only_pairs",
    }
    assert set(report["precision"]) == {
        "threshold",
        "sample",
        "per_format",
        "auto_enabled_formats",
        "blocked_formats",
        "owed_formats",
        "inapplicable_formats",
    }
    assert report["precision"]["threshold"] == {
        "min_precision": 0.98,
        "min_decided_candidates": 30,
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
