"""Tests for scripts/survey_non_bessarabian.py -- the offline name-free
survey of non-Bessarabian cached search responses.

The load-bearing assertions pin the classifier: the ODESSA no-hits banner
("No information found in this category") must classify a response empty,
and any document text must classify it non-empty. The survey must also
drop the Bessarabian category and non-search entries, and count distinct
searched names per category.

INV-05: every name token here is synthetic (SYNTHETIC_POOL-style) and
every URL is ``example.invalid`` -- no real personal data in tracked files.
The cache fixtures are built through ``cache_store.write_entry`` so the
tests exercise the real on-disk entry shape the survey iterates.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from odessa_tool import cache_store


def _load_survey_module():
    """Load scripts/survey_non_bessarabian.py from its repo path -- scripts/
    is not an importable package (same pattern test_registers_refusals.py
    uses for the register survey)."""
    path = Path(__file__).parent.parent / "scripts" / "survey_non_bessarabian.py"
    spec = importlib.util.spec_from_file_location("survey_non_bessarabian", path)
    assert spec is not None and spec.loader is not None, (
        "the non-Bessarabian survey must stay importable from scripts/"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_SURVEY = _load_survey_module()

#: The exact no-hits banner the ODESSA CGI emits, shaped like the committed
#: fixture tests/fixtures/search_results_no_hits.html.
_EMPTY_SHELL = (
    "<html><body><FONT COLOR=\"#ff0000\"><H4>"
    "No information found in this category </H4></FONT></body></html>"
)
_DOCUMENT_TEXT = (
    "husband:   Moosbeck         Jakob            1 Jan 1845 Arzis\n"
    "wife:      Kessler          Rosine           2 Jun 1848 Sterbweideenstal\n"
)

#: Synthetic search-result pages in each of the real ODESSA formats,
#: modeled on tests/fixtures/search_results_{h3_pre,dt,p_fallback}.html but
#: with placeholder titles/URLs so no real document metadata enters tracked
#: files (INV-05).
_H3_PRE_RESULTS = (
    "<html><head><title>Search Results</title></head><body>"
    "<H3>File:&nbsp;<font size=\"-1\">106,154</font>&nbsp;"
    "<A HREF=\"http://odessa3.org/collections/bess/koblenz/link/halle.txt\">"
    "Halle - a Koblenz Extraction</A></H3>"
    "<PRE>\nhusband:   Farnwald Adam 10 Aug 1846 Alexanderhilf\n</PRE>"
    "<H3>File:&nbsp;<font size=\"-1\">1,585,064</font>&nbsp;"
    "<A HREF=\"/collections/bess/koblenz/link/koblenz8.txt\">"
    "Film 8 - a Koblenz Extraction</A></H3>"
    "<PRE>\nFarnwald Magdalene 11 Jun 1881 Sofiental\n</PRE>"
    "</body></html>"
)
_DT_RESULTS = (
    "<html><body><dl>"
    "<dt><a href=\"/collections/families/sample_family.txt\">Sample Family Record</a> "
    "Johann Example born 1896 in Examplehilf. (4213 bytes)</dt>"
    "<dt><a href=\"/collections/obits/sample_obit.txt\">Obituary: Johann Example</a> "
    "Johann Example died 1982 in Exampleton. (1893 bytes)</dt>"
    "</dl></body></html>"
)
_P_FALLBACK_RESULTS = (
    "<html><body>"
    "<p><a href=\"collections/church/sample_baptisms.txt\">Sample Baptisms 1880-1890</a> "
    "Katharina Beispiel, baptized 1885 in Beispiel.</p>"
    "<p><a href=\"collections/church/sample_marriages.txt\">Sample Marriages</a> "
    "Johann Beispiel married Anna Beispield in 1883.</p>"
    "</body></html>"
)


def _entry(category: str, name: str, text: str, url: str) -> dict:
    """One synthetic cache entry in the real on-disk request-record shape."""
    return {
        "status_code": 200,
        "url": url,
        "text": text,
        "headers": {"Content-Type": "text/html"},
        "request": {
            "method": "POST",
            "url": url,
            "params": None,
            "data": {"query": name, "db": "1"},
            "search_name": name,
            "search_category": category,
            "at": "2026-01-01T00:00:00+00:00",
        },
    }


def _write_entry(cache_dir: Path, entry: dict) -> str:
    key = cache_store.cache_key(entry["request"]["method"], entry["url"],
                                entry["request"]["params"], entry["request"]["data"])
    cache_store.write_entry(cache_dir, key, entry)
    return key


# ---------------------------------------------------------------------------
# Classifier: empty shell vs document text
# ---------------------------------------------------------------------------

def test_classify_empty_is_true_for_the_no_hits_banner():
    assert _SURVEY.classify_empty(_EMPTY_SHELL) is True


def test_classify_empty_is_true_for_banner_buried_in_markup():
    """The marker is a substring check -- it must match even when the
    banner sits inside the full result-page shell."""
    assert _SURVEY.classify_empty(
        "<html><head><title>Search Results</title></head><body>"
        "No information found in this category</body></html>"
    ) is True


def test_classify_empty_is_false_for_document_text():
    assert _SURVEY.classify_empty(_DOCUMENT_TEXT) is False


def test_classify_empty_is_false_for_none_or_blank():
    assert _SURVEY.classify_empty(None) is False
    assert _SURVEY.classify_empty("") is False


# ---------------------------------------------------------------------------
# Filter: non-Bessarabian search responses only
# ---------------------------------------------------------------------------

def test_is_non_bessarabian_search_includes_other_categories():
    entry = _entry("Bibliography", "Moosbeck Jakob", _DOCUMENT_TEXT,
                   "https://example.invalid/bib.html")
    assert _SURVEY.is_non_bessarabian_search(entry) is True


def test_is_non_bessarabian_search_excludes_bessarabian():
    entry = _entry("Bessarabian Collection", "Moosbeck Jakob", _DOCUMENT_TEXT,
                   "https://example.invalid/bess.html")
    assert _SURVEY.is_non_bessarabian_search(entry) is False


def test_is_non_bessarabian_search_excludes_no_search_context():
    """A form-discovery GET carries an empty search_category and is not a
    category search -- it must be excluded, not lumped in as 'other'."""
    entry = _entry("", "", "", "https://example.invalid/search.html")
    assert _SURVEY.is_non_bessarabian_search(entry) is False


def test_is_non_bessarabian_search_excludes_missing_request_record():
    """A pre-audit entry with no request record is not a search."""
    entry = {"status_code": 200, "url": "https://example.invalid/x.html",
             "text": _DOCUMENT_TEXT, "headers": {"Content-Type": "text/html"}}
    assert _SURVEY.is_non_bessarabian_search(entry) is False


def test_is_non_bessarabian_search_excludes_none():
    assert _SURVEY.is_non_bessarabian_search(None) is False


# ---------------------------------------------------------------------------
# Name-only presence matcher (INV-02): matches_known_person
# ---------------------------------------------------------------------------

def test_matches_known_person_positive_given_and_surname():
    """A document carrying both the normalized given and surname matches."""
    text = "husband: Moosbeck Jakob 1 Jan 1845 Arzis"
    assert _SURVEY.matches_known_person(text, "Jakob", "Moosbeck") is True


def test_matches_known_person_either_order():
    """The given and surname may appear in either order -- the matcher is
    a substring check on each part, not on a fixed full-name order."""
    assert _SURVEY.matches_known_person("Jakob Moosbeck, farmer", "Jakob",
                                        "Moosbeck") is True
    assert _SURVEY.matches_known_person("Moosbeck, Jakob, farmer", "Jakob",
                                        "Moosbeck") is True


def test_matches_known_person_surname_only_no_match():
    """A surname without the given name is not a name-only match (D-08)."""
    text = "see Moosbeck for the land record"
    assert _SURVEY.matches_known_person(text, "Jakob", "Moosbeck") is False


def test_matches_known_person_given_only_no_match():
    """A given name without the surname is not a name-only match (D-08)."""
    text = "the Jakob mentioned in the register"
    assert _SURVEY.matches_known_person(text, "Jakob", "Moosbeck") is False


def test_matches_known_person_normalizes_case_diacritics_punctuation():
    """Matching goes through normalize_name, so case, diacritics and
    punctuation on either side must not defeat a genuine match."""
    text = "Husband: MOOSBECK, J\u00e4kob."
    assert _SURVEY.matches_known_person(text, "Jakob", "Moosbeck") is True


def test_matches_known_person_variant_resolved_match():
    """A person whose surname is a variant spelling matches a document
    carrying the variant-resolved canonical form (person_identity_key)."""
    from odessa_tool.normalization import VariantTable

    variant_table = VariantTable(
        surname_map={"moosbek": "moosbeck"},
        given_name_map={},
        place_map={},
    )
    # The document carries the canonical spelling; the person's raw surname
    # is the variant -- resolved through the table, it must match.
    text = "husband: Moosbeck Jakob 1 Jan 1845 Arzis"
    assert _SURVEY.matches_known_person(text, "Jakob", "Moosbek",
                                        variant_table) is True
    # Without the variant table the variant spelling does not match the
    # canonical document text (no fuzzy fallback).
    assert _SURVEY.matches_known_person(text, "Jakob", "Moosbek") is False


def test_matches_known_person_same_name_no_merge():
    """INV-02: the matcher is a pure, stateless predicate -- two people
    sharing a name are matched independently, and a match for one name
    never bleeds into a different person's result."""
    text = "husband: Moosbeck Jakob 1 Jan 1845 Arzis"

    # The same-named person matches on repeat calls (no one-shot state).
    assert _SURVEY.matches_known_person(text, "Jakob", "Moosbeck") is True
    assert _SURVEY.matches_known_person(text, "Jakob", "Moosbeck") is True

    # A different person whose name is not in the text must not match,
    # even after the same-named person above matched -- no identity merge.
    assert _SURVEY.matches_known_person(text, "Rosine", "Kessler") is False


def test_matches_known_person_blank_text_or_name_no_match():
    """Blank text or a person missing either name part can never match."""
    text = "husband: Moosbeck Jakob 1 Jan 1845 Arzis"
    assert _SURVEY.matches_known_person(None, "Jakob", "Moosbeck") is False
    assert _SURVEY.matches_known_person("", "Jakob", "Moosbeck") is False
    assert _SURVEY.matches_known_person(text, "", "Moosbeck") is False
    assert _SURVEY.matches_known_person(text, "Jakob", "") is False
    assert _SURVEY.matches_known_person(text, "", "") is False


# ---------------------------------------------------------------------------
# Snippet window extraction (T02)
# ---------------------------------------------------------------------------

def test_extract_snippet_window_around_surname():
    text = "husband: Moosbeck Jakob 1 Jan 1845 Arzis, farmer, son of Moosbeck Peter"
    snippet = _SURVEY.extract_snippet(text, "Moosbeck", "Jakob", radius=10)
    # The window starts 10 chars before the first "Moosbeck" and ends 10
    # chars after it.
    assert "Moosbeck" in snippet
    assert snippet.startswith("husband: Mo")
    assert len(snippet) <= 10 + len("Moosbeck") + 10


def test_extract_snippet_falls_back_to_given():
    """When the surname does not appear verbatim (variant spelling), the
    window falls back to the given name's first occurrence."""
    text = "record for Jakob, born Arzis"
    snippet = _SURVEY.extract_snippet(text, "Moosbeck", "Jakob", radius=6)
    assert "Jakob" in snippet


def test_extract_snippet_head_when_no_name_occurs():
    """When neither name appears, the window is the head of the text -- a
    representative (not empty) snippet, never a crash."""
    text = "some unrelated register line without either name"
    snippet = _SURVEY.extract_snippet(text, "Moosbeck", "Jakob", radius=10)
    assert snippet == text[:10]


def test_extract_snippet_blank_text_returns_empty():
    assert _SURVEY.extract_snippet("", "Moosbeck", "Jakob") == ""
    assert _SURVEY.extract_snippet(None, "Moosbeck", "Jakob") == ""


# ---------------------------------------------------------------------------
# Name-match report (T02): build + render + write over synthetic cache
# ---------------------------------------------------------------------------

def _fake_export(people: dict[str, tuple[str, str]]) -> object:
    """A minimal ReviewExport stand-in carrying only the two fields
    build_name_match_report reads: people_by_id and variant_table."""
    from types import SimpleNamespace

    return SimpleNamespace(
        people_by_id={
            pid: {"primary_given": g, "primary_surname": s}
            for pid, (g, s) in people.items()
        },
        variant_table=None,
    )


def test_build_name_match_report_matches_per_person_and_document(tmp_path):
    """Each known person matches only the document carrying their name;
    the report holds one record per (person, document) with a snippet and
    the source URL, grouped by category then person."""
    _write_entry(tmp_path, _entry(
        "Bibliography", "Farnwald Adam", _H3_PRE_RESULTS,
        "https://example.invalid/bib.html"))
    export = _fake_export({
        "p-adam": ("Adam", "Farnwald"),
        "p-mag": ("Magdalene", "Farnwald"),
    })

    report = _SURVEY.build_name_match_report(tmp_path, export)

    assert set(report["matches"]) == {"Bibliography"}
    bib = report["matches"]["Bibliography"]
    assert set(bib) == {"p-adam", "p-mag"}

    adam = bib["p-adam"]
    assert adam["given"] == "Adam" and adam["surname"] == "Farnwald"
    assert len(adam["records"]) == 1
    rec = adam["records"][0]
    assert rec["title"] == "Halle - a Koblenz Extraction"
    assert rec["source_url"] == "http://odessa3.org/collections/bess/koblenz/link/halle.txt"
    assert "Farnwald" in rec["snippet"]

    mag = bib["p-mag"]
    assert mag["records"][0]["title"] == "Film 8 - a Koblenz Extraction"
    assert "Farnwald" in mag["records"][0]["snippet"]

    assert report["unmatched"] == {}


def test_build_name_match_report_unmatched_documents(tmp_path):
    """A document that matches no known person lands in the unmatched
    section (unknown names dropped with a note, not guessed)."""
    _write_entry(tmp_path, _entry(
        "Bibliography", "Example Johann", _DT_RESULTS,
        "https://example.invalid/bib.html"))
    export = _fake_export({"p-adam": ("Adam", "Farnwald")})

    report = _SURVEY.build_name_match_report(tmp_path, export)

    assert report["matches"] == {}
    assert set(report["unmatched"]) == {"Bibliography"}
    titles = [r["title"] for r in report["unmatched"]["Bibliography"]]
    assert "Sample Family Record" in titles
    assert "Obituary: Johann Example" in titles


def test_build_name_match_report_skips_empty_and_bessarabian(tmp_path):
    """Empty responses and Bessarabian searches contribute nothing to the
    report, exactly like the count survey."""
    _write_entry(tmp_path, _entry(
        "Bibliography", "Farnwald Adam", _EMPTY_SHELL,
        "https://example.invalid/bib-empty.html"))
    _write_entry(tmp_path, _entry(
        "Bessarabian Collection", "Farnwald Adam", _H3_PRE_RESULTS,
        "https://example.invalid/bess.html"))
    export = _fake_export({"p-adam": ("Adam", "Farnwald")})

    report = _SURVEY.build_name_match_report(tmp_path, export)

    assert report["matches"] == {}
    assert report["unmatched"] == {}


def test_build_name_match_report_empty_cache(tmp_path):
    export = _fake_export({"p-adam": ("Adam", "Farnwald")})
    assert _SURVEY.build_name_match_report(tmp_path, export) == {
        "matches": {}, "unmatched": {},
    }


def test_render_name_match_report_contains_sections():
    report = {
        "matches": {
            "Bibliography": {
                "p-adam": {
                    "given": "Adam", "surname": "Farnwald",
                    "records": [{
                        "title": "Halle - a Koblenz Extraction",
                        "source_url": "http://odessa3.org/collections/bess/link/halle.txt",
                        "snippet": "husband: Farnwald Adam 10 Aug 1846 Alexanderhilf",
                    }],
                },
            },
        },
        "unmatched": {
            "Cemetery Records": [{
                "title": "Sample Family Record",
                "source_url": "https://odessa3.org/collections/families/sample_family.txt",
            }],
        },
    }

    text = _SURVEY.render_name_match_report(report)

    assert "## Matches" in text
    assert "### Bibliography" in text
    assert "#### Adam Farnwald" in text
    assert "Halle - a Koblenz Extraction" in text
    assert "husband: Farnwald Adam 10 Aug 1846 Alexanderhilf" in text
    assert "## Unmatched documents" in text
    assert "### Cemetery Records" in text
    assert "Sample Family Record" in text


def test_write_name_match_report_writes_file(tmp_path):
    report = {
        "matches": {"Bibliography": {"p-adam": {
            "given": "Adam", "surname": "Farnwald",
            "records": [{"title": "T", "source_url": "https://example.invalid/t.txt",
                        "snippet": "Farnwald Adam"}],
        }}},
        "unmatched": {},
    }

    out = tmp_path / "results"
    path = _SURVEY.write_name_match_report(report, out)

    assert path == out / _SURVEY.REPORT_FILENAME
    assert path.is_file()
    assert "Adam Farnwald" in path.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Survey: per-category counts over synthetic on-disk entries
# ---------------------------------------------------------------------------

def test_survey_counts_empty_and_non_empty_per_category(tmp_path):
    _write_entry(tmp_path, _entry(
        "Bibliography", "Moosbeck Jakob", _DOCUMENT_TEXT,
        "https://example.invalid/bib-doc.html"))
    _write_entry(tmp_path, _entry(
        "Bibliography", "Moosbeck Jakob", _EMPTY_SHELL,
        "https://example.invalid/bib-empty.html"))
    _write_entry(tmp_path, _entry(
        "Cemetery Records", "Kessler Rosine", _EMPTY_SHELL,
        "https://example.invalid/cem-empty.html"))

    summary = _SURVEY.survey(tmp_path)

    assert summary["Bibliography"] == {"names": 1, "empty": 1, "non_empty": 1}
    assert summary["Cemetery Records"] == {"names": 1, "empty": 1, "non_empty": 0}


def test_survey_counts_distinct_names_not_responses(tmp_path):
    """Two responses for the same name string count as one searched name
    (the per-category set dedupes), while each response still counts
    toward empty/non-empty."""
    _write_entry(tmp_path, _entry(
        "Bibliography", "Moosbeck Jakob", _DOCUMENT_TEXT,
        "https://example.invalid/a.html"))
    # Same search_name, but a different data payload so the cache key
    # (and therefore the entry) differs -- the survey must still collapse
    # the two into one searched name.
    second = _entry(
        "Bibliography", "Moosbeck Jakob", _DOCUMENT_TEXT,
        "https://example.invalid/b.html")
    second["request"]["data"]["db"] = "2"
    _write_entry(tmp_path, second)

    summary = _SURVEY.survey(tmp_path)

    assert summary["Bibliography"]["names"] == 1
    assert summary["Bibliography"]["non_empty"] == 2


def test_survey_counts_each_name_order_as_a_distinct_name(tmp_path):
    """The engine searches each name in both orders; each order is a
    distinct search_name string and therefore a distinct searched name."""
    _write_entry(tmp_path, _entry(
        "Bibliography", "Moosbeck Jakob", _DOCUMENT_TEXT,
        "https://example.invalid/a.html"))
    _write_entry(tmp_path, _entry(
        "Bibliography", "Jakob Moosbeck", _DOCUMENT_TEXT,
        "https://example.invalid/b.html"))

    summary = _SURVEY.survey(tmp_path)

    assert summary["Bibliography"]["names"] == 2
    assert summary["Bibliography"]["non_empty"] == 2


def test_survey_skips_bessarabian_and_non_search_entries(tmp_path):
    _write_entry(tmp_path, _entry(
        "Bessarabian Collection", "Moosbeck Jakob", _DOCUMENT_TEXT,
        "https://example.invalid/bess.html"))
    # A form-discovery GET (no search context) -- not a category search.
    _write_entry(tmp_path, _entry(
        "", "", _DOCUMENT_TEXT, "https://example.invalid/search.html"))
    _write_entry(tmp_path, _entry(
        "Bibliography", "Kessler Rosine", _EMPTY_SHELL,
        "https://example.invalid/bib.html"))

    summary = _SURVEY.survey(tmp_path)

    assert set(summary) == {"Bibliography"}
    assert summary["Bibliography"] == {"names": 1, "empty": 1, "non_empty": 0}


def test_survey_skips_corrupt_entries(tmp_path):
    """A corrupt entry yields None from iter_entries and must not break the
    survey or leak into any category's counts."""
    good = _entry("Bibliography", "Moosbeck Jakob", _DOCUMENT_TEXT,
                  "https://example.invalid/good.html")
    _write_entry(tmp_path, good)
    corrupt_key = cache_store.cache_key("GET", "https://example.invalid/corrupt.html")
    (tmp_path / f"{corrupt_key}.json.gz").write_bytes(b"\x1f\x8b not gzip")

    summary = _SURVEY.survey(tmp_path)

    assert summary == {"Bibliography": {"names": 1, "empty": 0, "non_empty": 1}}


def test_survey_on_empty_dir_returns_empty_dict(tmp_path):
    assert _SURVEY.survey(tmp_path) == {}


# ---------------------------------------------------------------------------
# Document identity extraction (T02): title + http URL per non-empty response
# ---------------------------------------------------------------------------

def test_extract_document_identities_h3_pre_format():
    """The real h3/pre result format yields (title, absolutised URL) per
    hit; relative hrefs get the ODESSA base prepended."""
    assert _SURVEY.extract_document_identities(_H3_PRE_RESULTS) == [
        ("Halle - a Koblenz Extraction",
         "http://odessa3.org/collections/bess/koblenz/link/halle.txt"),
        ("Film 8 - a Koblenz Extraction",
         "https://odessa3.org/collections/bess/koblenz/link/koblenz8.txt"),
    ]


def test_extract_document_identities_dt_format():
    """The <dl><dt> result format yields one (title, URL) pair per dt."""
    assert _SURVEY.extract_document_identities(_DT_RESULTS) == [
        ("Sample Family Record",
         "https://odessa3.org/collections/families/sample_family.txt"),
        ("Obituary: Johann Example",
         "https://odessa3.org/collections/obits/sample_obit.txt"),
    ]


def test_extract_document_identities_p_fallback_format():
    """The bare-<p> fallback yields one (title, URL) pair per paragraph
    carrying an anchor."""
    assert _SURVEY.extract_document_identities(_P_FALLBACK_RESULTS) == [
        ("Sample Baptisms 1880-1890",
         "https://odessa3.org/collections/church/sample_baptisms.txt"),
        ("Sample Marriages",
         "https://odessa3.org/collections/church/sample_marriages.txt"),
    ]


def test_extract_document_identities_empty_shell_returns_none():
    """The no-hits banner parses to no hits, so an empty response yields
    an empty identity list -- never a spurious document."""
    assert _SURVEY.extract_document_identities(_EMPTY_SHELL) == []


def test_extract_document_identities_blank_or_none_returns_none():
    assert _SURVEY.extract_document_identities("") == []
    assert _SURVEY.extract_document_identities(None) == []


# ---------------------------------------------------------------------------
# Document inventory (T02): per-category (title, URL) grouping
# ---------------------------------------------------------------------------

def test_document_inventory_groups_by_category(tmp_path):
    _write_entry(tmp_path, _entry(
        "Bibliography", "Moosbeck Jakob", _H3_PRE_RESULTS,
        "https://example.invalid/bib.html"))
    _write_entry(tmp_path, _entry(
        "Cemetery Records", "Kessler Rosine", _DT_RESULTS,
        "https://example.invalid/cem.html"))
    # An empty response contributes nothing to the inventory.
    _write_entry(tmp_path, _entry(
        "Bibliography", "Moosbeck Jakob", _EMPTY_SHELL,
        "https://example.invalid/bib-empty.html"))

    inventory = _SURVEY.document_inventory(tmp_path)

    assert set(inventory) == {"Bibliography", "Cemetery Records"}
    assert inventory["Bibliography"] == [
        ("Halle - a Koblenz Extraction",
         "http://odessa3.org/collections/bess/koblenz/link/halle.txt"),
        ("Film 8 - a Koblenz Extraction",
         "https://odessa3.org/collections/bess/koblenz/link/koblenz8.txt"),
    ]
    assert inventory["Cemetery Records"] == [
        ("Sample Family Record",
         "https://odessa3.org/collections/families/sample_family.txt"),
        ("Obituary: Johann Example",
         "https://odessa3.org/collections/obits/sample_obit.txt"),
    ]


def test_document_inventory_skips_bessarabian_and_empty(tmp_path):
    _write_entry(tmp_path, _entry(
        "Bessarabian Collection", "Moosbeck Jakob", _H3_PRE_RESULTS,
        "https://example.invalid/bess.html"))
    _write_entry(tmp_path, _entry(
        "Bibliography", "Kessler Rosine", _EMPTY_SHELL,
        "https://example.invalid/bib-empty.html"))

    assert _SURVEY.document_inventory(tmp_path) == {}


def test_document_inventory_on_empty_dir_returns_empty_dict(tmp_path):
    assert _SURVEY.document_inventory(tmp_path) == {}


# ---------------------------------------------------------------------------
# INV-05 source-safety guards (T01)
# ---------------------------------------------------------------------------
#
# The survey is a read-only measurement over the cache and the review export.
# These guards pin the invariant boundary: the script's tracked source is
# name-free, its name-bearing report is written only under the gitignored
# output dir, its stdout never leaks a searched name or document row text,
# and it structurally cannot mutate the graph or fabricate a person/edge.

_SURVEY_SOURCE = Path(__file__).parent.parent / "scripts" / "survey_non_bessarabian.py"

#: Symbols the survey must never reach for — any of these in the script's
#: source would mean it can construct or mutate the graph (INV-01) rather
#: than only measure the cache.
_GRAPH_SYMBOLS = (
    "PersonGraph",
    "add_relationship",
    "add_person",
    "get_or_create_person",
    "merge_person_attrs",
    "from odessa_tool.graph",
    "import graph",
)


def test_survey_source_is_structurally_read_only():
    """INV-01: the survey only reads cache_store, parsing, normalization and
    review_harness. Its source must never import the graph machinery, so it
    cannot mutate PersonGraph, add a person, or link an edge."""
    source = _SURVEY_SOURCE.read_text(encoding="utf-8")
    for symbol in _GRAPH_SYMBOLS:
        assert symbol not in source, (
            f"survey source references {symbol!r} — a survey that can reach "
            "the graph violates INV-01 (read-only measurement)"
        )


def test_survey_is_read_only_over_the_cache(tmp_path):
    """INV-01: running the survey leaves the cache byte-identical and returns
    only plain counts/strings — no Person node, no Relationship edge."""
    _write_entry(tmp_path, _entry(
        "Bibliography", "Moosbeck Jakob", _H3_PRE_RESULTS,
        "https://example.invalid/bib.html"))
    _write_entry(tmp_path, _entry(
        "Bibliography", "Moosbeck Jakob", _EMPTY_SHELL,
        "https://example.invalid/bib-empty.html"))

    before = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}

    summary = _SURVEY.survey(tmp_path)
    inventory = _SURVEY.document_inventory(tmp_path)
    report = _SURVEY.build_name_match_report(tmp_path, _fake_export({
        "p-adam": ("Adam", "Farnwald"),
    }))

    after = {p.name: p.read_bytes() for p in tmp_path.iterdir() if p.is_file()}
    assert before == after, "the survey mutated the cache directory (INV-01)"

    # The return values are plain containers: counts are ints, document
    # identities are (title, url) strings, and the report holds dicts.
    for row in summary.values():
        assert all(isinstance(v, int) for v in row.values())
    for docs in inventory.values():
        assert all(
            isinstance(t, str) and isinstance(u, str) for t, u in docs
        )
    assert set(report) == {"matches", "unmatched"}


def test_survey_never_fabricates_a_person_or_edge(tmp_path):
    """INV-02/INV-03: a document that references only part of a name (or no
    known person) never fabricates a matched person, and the unmatched list
    carries only a (title, source_url) pair — there is no edge shape to
    fabricate anywhere in the report."""
    # A result page whose paragraph text carries only the surname (no given
    # name): it parses to a hit, but matches no known person.
    _write_entry(tmp_path, _entry(
        "Bibliography", "Moosbeck",
        "<html><body><p><a href=\"collections/land/moosbeck.txt\">"
        "Land record</a> see Moosbeck for the land record.</p></body></html>",
        "https://example.invalid/bib.html"))
    export = _fake_export({"p-jakob": ("Jakob", "Moosbeck")})

    report = _SURVEY.build_name_match_report(tmp_path, export)

    # No person is fabricated from a partial name — INV-02's no-guess rule.
    assert report["matches"] == {}
    # The unmatched entry is a (title, source_url) pair, never a person or
    # a relationship link.
    for record in report["unmatched"]["Bibliography"]:
        assert set(record) == {"title", "source_url"}


def _load_scanner():
    """Load scripts/scan_personal_data.py under a distinct module name (the
    same path-load pattern test_invariants.py uses), so this guard exercises
    exactly the scanner the CLI wraps without colliding with the name that
    test_invariants.py registers."""
    scanner_path = Path(__file__).parent.parent / "scripts" / "scan_personal_data.py"
    spec = importlib.util.spec_from_file_location(
        "scan_personal_data_survey_guard", scanner_path
    )
    assert spec is not None and spec.loader is not None, (
        "the INV-05 scanner must stay importable from scripts/"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_survey_source_contains_no_watchlisted_personal_names():
    """INV-05: the survey's tracked source must carry no watchlisted personal
    identifier. Scanned with the operator watchlist; skipped (loudly, as the
    scanner itself does) when the watchlist is absent on a fresh clone."""
    scanner = _load_scanner()
    watchlist = scanner.load_watchlist()
    if watchlist is None or watchlist.is_empty:
        pytest.skip(
            "no personal-data watchlist found — INV-05's watchlist scan needs "
            "operator state (expected on fresh clones)"
        )
    hits = scanner.scan_file(_SURVEY_SOURCE, watchlist)
    assert not hits, (
        f"survey source carries {len(hits)} watchlisted personal identifier(s) "
        "— the script must stay name-free (INV-05)"
    )


def test_name_match_report_is_written_only_under_gitignored_dir():
    """INV-05: the name-bearing report's only on-disk home is the gitignored
    output dir. The default dir and the report filename are both name-free,
    and odessa_results/ is gitignored, so names and snippets never enter
    tracked files."""
    if shutil.which("git") is None:
        pytest.skip("git not available — cannot run git check-ignore")

    assert _SURVEY.DEFAULT_REPORT_DIR == "odessa_results"
    assert _SURVEY.REPORT_FILENAME == "non_bessarabian_name_match_report.md"

    repo_root = Path(__file__).parent.parent
    result = subprocess.run(
        ["git", "check-ignore", "-q", "odessa_results/"],
        cwd=repo_root,
        capture_output=True,
    )
    assert result.returncode == 0, (
        "odessa_results/ is NOT gitignored — the name-match report would be "
        "committed, violating INV-05"
    )


def test_survey_stdout_is_name_free(tmp_path, capsys):
    """INV-05: the survey's stdout carries only category names, counts,
    document titles and URLs — never a searched name or document row text.
    The searched names and row text live in the synthetic cache, so if any
    of them reaches stdout the name-free contract is broken."""
    _write_entry(tmp_path, _entry(
        "Bibliography", "Moosbeck Jakob", _H3_PRE_RESULTS,
        "https://example.invalid/bib.html"))
    _write_entry(tmp_path, _entry(
        "Cemetery Records", "Kessler Rosine", _EMPTY_SHELL,
        "https://example.invalid/cem.html"))

    rc = _SURVEY.main(["--cache-dir", str(tmp_path)])
    assert rc == 0
    out = capsys.readouterr().out

    # Category names, counts, and the name-free document title/URL appear.
    assert "Bibliography" in out
    assert "Cemetery Records" in out
    assert "Halle - a Koblenz Extraction" in out
    assert "odessa3.org" in out

    # No searched name or document row text may leak to stdout (INV-05).
    # (Only the actual name tokens are asserted — "husband:"-style labels
    # and dates are not personal data, and a bare label literal would trip
    # the fixture-shape audit's sheet-label regex.)
    for forbidden in ("Moosbeck", "Jakob", "Kessler", "Rosine", "Farnwald",
                      "Adam"):
        assert forbidden not in out, (
            f"{forbidden!r} leaked to survey stdout — the name-free contract "
            "is broken (INV-05)"
        )
