"""Tests for the CHRONICLE registry seam (M082/S03/T02).

S01 taught the registry's satellite detector to claim a village-chronicle
compilation as ``CHRONICLE``; S03/T01 added the module adapter.  T02 is the
dispatch-table + projection change that makes the claim produce something:

* ``_parse_chronicle_records`` registers the adapter behind the same
  refusal translation every other satellite parser uses;
* ``_project_chronicle_records`` projects the flat rows subject-relative: a
  row naming the subject yields their own dated ``PersonFact``; a parent-child
  or marriage row yields a review ``CandidateFact`` when either endpoint is
  the subject, and nothing for a stranger;
* no branch builds a ``ParentChildFact`` or ``MarriageFact`` -- a chronicle
  relationship stays a candidate until the review gate accepts it (D208);
* ``PARSER_VERSION`` is bumped so a document cached under the S01
  ``no-parser-registered`` refusal is re-read.

The fixture is synthetic (INV-05): every name is in the committed pool and
every place is one the suite already uses.  The row shape is the layout's own
given-first ``, born`` grammar, not a real family row.
"""

from __future__ import annotations

import logging

import pytest

from odessa_tool import non_bessarabian as nb
from odessa_tool.candidate_facts import candidate_stable_id
from odessa_tool.non_bessarabian import DocumentFormat, ParsedRecord

#: The crawled document's URL is provenance only; it never selects the format.
CHRONICLE_URL = "https://example.invalid/bess/chron/testdorf.txt"

#: Three rows clear the detector's floor.  The first row is the subject's own:
#: a stated birth, two named parents and a marriage with a year.
CHRONICLE_TEXT = "\n".join(
    [
        "Testdorf village chronicle, 1880-1920",
        "",
        "Anna Mustermann, born 12 Oct 1888 in Testdorf, daughter of Johann "
        "Mustermann and Maria Weber, married Karl Adler in 1910",
        "Johann Adler, born 3 Mar 1890 in Alt Arcis, son of Georg Adler and "
        "Anna Kessler",
        "Maria Weber, born 7 Jul 1894 in Testdorf, daughter of Karl Weber and "
        "Anna Vogt",
    ]
)

#: A document with rows but no row naming the stranger the read asks about.
SUBJECT = ("Anna", "Mustermann")
STRANGER = ("Wilhelm", "Kessler")


# ---------------------------------------------------------------------------
# Registration: the dispatch table and the cache-version bump
# ---------------------------------------------------------------------------


def test_chronicle_is_registered_and_dispatches_end_to_end():
    assert DocumentFormat.CHRONICLE in nb.registered_formats()

    parsed = nb.parse_document(CHRONICLE_TEXT, CHRONICLE_URL)
    assert parsed.format is DocumentFormat.CHRONICLE
    assert parsed.refusal_reason is None
    assert all(isinstance(record, ParsedRecord) for record in parsed.records)


def test_parser_version_is_bumped_past_the_detection_only_state():
    """S01 shipped detection only; without the bump a warm cache would keep a
    document's old ``no-parser-registered`` refusal forever."""
    assert nb.PARSER_VERSION == "5"


# ---------------------------------------------------------------------------
# Projection: a dated own-person fact plus review-gated candidates
# ---------------------------------------------------------------------------


def test_the_subject_row_yields_a_dated_person_fact():
    result = nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, *SUBJECT, CHRONICLE_URL
    )

    assert result.format is DocumentFormat.CHRONICLE
    assert result.refusal_reason is None
    assert len(result.person_facts) == 1
    fact = result.person_facts[0]
    assert fact.raw_name == "Anna Mustermann"
    assert fact.birth_year == "1888"
    assert fact.birth_place == "Testdorf"
    assert fact.sex == "F"
    assert fact.is_subject is True
    assert fact.death_year is None
    assert fact.document_url == CHRONICLE_URL


def test_the_subject_row_yields_one_parent_candidate_per_named_parent():
    result = nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, *SUBJECT, CHRONICLE_URL
    )

    pairs = sorted(
        (candidate.subject_name, candidate.relative_name)
        for candidate in result.candidates
        if candidate.kind == "parent-child"
    )
    assert pairs == [
        ("Johann Mustermann", "Anna Mustermann"),
        ("Maria Weber", "Anna Mustermann"),
    ]
    for candidate in result.candidates:
        if candidate.kind != "parent-child":
            continue
        assert (candidate.format, candidate.role) == (
            "CHRONICLE",
            "parent",
        )
        # The row's birth data is the child's, so it rides the relative side.
        assert (candidate.relative_birth_year, candidate.relative_birth_place) == (
            1888,
            "Testdorf",
        )
        assert candidate.marriage_year is None


def test_the_subject_row_yields_one_marriage_candidate_with_the_year():
    result = nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, *SUBJECT, CHRONICLE_URL
    )

    marriage = [
        candidate
        for candidate in result.candidates
        if candidate.kind == "marriage"
    ]
    assert len(marriage) == 1
    candidate = marriage[0]
    assert candidate.role == "spouse"
    assert (candidate.subject_name, candidate.relative_name) == (
        "Anna Mustermann",
        "Karl Adler",
    )
    assert candidate.marriage_year == 1910


def test_the_relationship_fact_lists_stay_empty():
    """The load-bearing D208 gate: a chronicle relationship is a candidate,
    never a pre-review graph edge."""
    result = nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, *SUBJECT, CHRONICLE_URL
    )
    assert result.parent_child_facts == []
    assert result.marriages == []


def test_a_parent_subject_yields_only_the_pair_that_names_them():
    """Read for a parent, the row states that parent's claim on the child and
    nothing about the parent's own birth (the row never stated it)."""
    result = nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, "Johann", "Mustermann", CHRONICLE_URL
    )
    assert result.person_facts == []
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert (candidate.kind, candidate.subject_name, candidate.relative_name) == (
        "parent-child",
        "Johann Mustermann",
        "Anna Mustermann",
    )


def test_a_spouse_subject_sees_the_same_marriage_candidate():
    result = nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, "Karl", "Adler", CHRONICLE_URL
    )
    marriage = [
        candidate
        for candidate in result.candidates
        if candidate.kind == "marriage"
    ]
    assert len(marriage) == 1
    assert (marriage[0].subject_name, marriage[0].relative_name) == (
        "Anna Mustermann",
        "Karl Adler",
    )
    assert marriage[0].marriage_year == 1910


def test_a_stranger_emits_nothing():
    result = nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, *STRANGER, CHRONICLE_URL
    )
    assert result.person_facts == []
    assert result.candidates == []
    assert result.parent_child_facts == []
    assert result.marriages == []


def test_every_row_keeps_its_provenance_on_the_candidate():
    result = nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, *SUBJECT, CHRONICLE_URL
    )
    for candidate in result.candidates:
        assert candidate.document_url == CHRONICLE_URL
        assert candidate.row_index == 2
        assert "Anna Mustermann" in candidate.evidence_snippet


# ---------------------------------------------------------------------------
# The extraction seam sees no relationship facts
# ---------------------------------------------------------------------------


def test_the_extraction_seam_adds_no_relationship_fact():
    """The registry-derived facts carry no relationship, and the subject's own
    dated fact survives the fold.

    The legacy narrative ``PATTERNS`` scanner runs independently on any text
    and can still emit ``RelationCandidate`` rows for prose-shaped sentences
    (documented in ``docs/open_tasks.md`` section 96); that path predates this
    parser and is not the CHRONICLE projection.
    """
    from odessa_tool.extraction import extract_relatives

    result = extract_relatives(CHRONICLE_TEXT, *SUBJECT, CHRONICLE_URL)

    assert result.parent_child_facts == []
    assert result.marriages == []
    assert [fact.raw_name for fact in result.person_facts] == [
        "Anna Mustermann"
    ]


def test_the_registry_projection_builds_no_parent_child_or_marriage_fact():
    """The D208 boundary at its source: the CHRONICLE branch fills only
    ``person_facts`` and ``candidates`` for every kind of subject."""
    for given, surname in (
        SUBJECT,
        ("Johann", "Mustermann"),
        ("Karl", "Adler"),
        ("Anna", "Vogt"),
    ):
        result = nb.non_bessarabian_candidates(
            CHRONICLE_TEXT, given, surname, CHRONICLE_URL
        )
        assert result.parent_child_facts == []
        assert result.marriages == []


# ---------------------------------------------------------------------------
# Candidate store and parsed-document cache round-trips
# ---------------------------------------------------------------------------


def test_candidates_round_trip_through_the_candidate_store(tmp_path):
    from odessa_tool.candidate_facts import CandidateStore

    store = CandidateStore(tmp_path / "candidates.jsonl")

    nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, *SUBJECT, CHRONICLE_URL, candidate_store=store
    )
    rows = store.projection()
    assert len(rows) == 3
    assert {row["kind"] for row in rows} == {"parent-child", "marriage"}
    assert {row["format"] for row in rows} == {"CHRONICLE"}
    assert {row["status"] for row in rows} == {"pending"}

    marriage_id = next(
        row["candidate_id"] for row in rows if row["kind"] == "marriage"
    )
    store.set_status(marriage_id, "accepted")

    nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, *SUBJECT, CHRONICLE_URL, candidate_store=store
    )
    assert store.status_of(marriage_id) == "accepted"
    assert len(store.projection()) == 3


def test_the_flat_records_round_trip_through_the_parsed_cache(tmp_path):
    first, first_hit = nb.parse_document_cached(
        CHRONICLE_TEXT, CHRONICLE_URL, cache_dir=tmp_path
    )
    assert first_hit is False
    assert first.format is DocumentFormat.CHRONICLE
    assert first.refusal_reason is None
    # 3 anchor rows + 2 parent edges on each of the three rows + 1 marriage
    # edge = 10 flat rows.
    assert len(first.records) == 10

    second, second_hit = nb.parse_document_cached(
        CHRONICLE_TEXT, CHRONICLE_URL, cache_dir=tmp_path
    )
    assert second_hit is True
    assert second.records == first.records
    assert all(isinstance(record, ParsedRecord) for record in second.records)

    parent_row = next(
        record for record in second.records if record.kind == "parent-child"
    )
    assert (parent_row.name, parent_row.child) == (
        "Johann Mustermann",
        "Anna Mustermann",
    )
    assert parent_row.birth_place == "Testdorf"
    marriage_row = next(
        record for record in second.records if record.kind == "marriage"
    )
    assert marriage_row.event_date == "1910"


def test_the_cached_path_reports_the_same_candidates(tmp_path):
    first = nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, *SUBJECT, CHRONICLE_URL, cache_dir=tmp_path
    )
    second = nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, *SUBJECT, CHRONICLE_URL, cache_dir=tmp_path
    )
    assert second.cache_hit is True
    assert second.candidates == first.candidates
    assert second.person_facts == first.person_facts
    assert [candidate_stable_id(c) for c in second.candidates] == [
        candidate_stable_id(c) for c in first.candidates
    ]


def test_a_repeated_document_read_collapses_to_one_candidate_per_claim():
    first = nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, *SUBJECT, CHRONICLE_URL
    )
    second = nb.non_bessarabian_candidates(
        CHRONICLE_TEXT, *SUBJECT, CHRONICLE_URL
    )
    assert len(first.candidates) == len(second.candidates) == 3
    assert len({candidate_stable_id(c) for c in second.candidates}) == 3


# ---------------------------------------------------------------------------
# Observability: the seam's per-document line
# ---------------------------------------------------------------------------


def test_the_seam_logs_format_rows_and_candidate_kinds_name_free(caplog):
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        nb.non_bessarabian_candidates(
            CHRONICLE_TEXT, *SUBJECT, CHRONICLE_URL
        )

    text = caplog.text
    assert "format=CHRONICLE" in text
    assert "rows=10" in text
    assert "candidates=3" in text
    assert "candidate_kinds=marriage=1,parent-child=2" in text
    assert "Mustermann" not in text
    assert "Anna" not in text


def test_a_stranger_row_is_logged_as_no_candidate(caplog):
    with caplog.at_level(logging.DEBUG, logger="odessa"):
        nb.non_bessarabian_candidates(
            CHRONICLE_TEXT, *STRANGER, CHRONICLE_URL
        )
    text = caplog.text
    assert "format=CHRONICLE" in text
    assert "candidates=0" in text
    assert "candidate_kinds=none" in text
    assert "Kessler" not in text


# ---------------------------------------------------------------------------
# Fail-closed dispatch: a chronicle document with no row refuses by name
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   \n\n  \n",
    ],
)
def test_an_empty_document_still_refuses_at_the_registry(text):
    parsed = nb.parse_document(text, CHRONICLE_URL)
    assert parsed.format is DocumentFormat.UNKNOWN
    assert parsed.records == ()
    assert parsed.refusal_reason == nb.REFUSAL_EMPTY_DOCUMENT
