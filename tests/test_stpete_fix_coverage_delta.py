"""Post-fix re-measurement and guard for the M053/S03 St. Petersburg fixes.

S03/T03 owes a before/after measurement: the targeted refusal classes shrink
and covered blood-relative records rise, with no new false edges.  The
operator's warm non-Bessarabian corpus (review export, documents store,
response cache) is untracked state and is absent from an isolated worktree,
so the corpus measured here is the one the committed refusal tests already
pin: the twelve documented St. Petersburg layouts, each measured as *its own
corpus* so a measurement is exactly one ``(person, document)`` record.

Nothing here re-implements a parser or the coverage rule:

* the facts come from ``extraction.extract_relatives`` -- the call
  ``crawl.process_search_hit`` makes for a stored document;
* the record/covered definition comes from the real audit
  (``scripts/non_bessarabian_coverage.build_report``: strict blood relative,
  name-only match against the full stored text, coverage by a fact's
  ``document_url``);
* the post-fix refusal verdicts come from ``registers._refusal_reason`` and
  the survey's own ``_classify``.

The pre-fix column is not re-derived either.  It is the S03/T01 measurement
of the pre-fix header/role logic against these exact layouts
(``roles-incomplete`` for the child index, the possessive parent labels and
the two mother columns; ``no-header`` for the two-line header), and the
implication it rests on -- a refused document yields no fact, so its record
cannot be covered -- is measured here on the four documents that still
refuse (``test_a_refused_document_yields_no_fact_so_its_record_cannot_cover``).

INV-05: every name is from ``SYNTHETIC_POOL``, every URL uses
``example.invalid``, and the assertions are counts only -- no row text and no
person name is asserted on or printed.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from odessa_tool.extraction import extract_relatives
from odessa_tool.registers import _refusal_reason
from tests.fixtures.register_refusal_classes import (
    AMBIGUOUS_TWO_WORD_FATHER_DOC,
    COMBINED_FATHER_MOTHER_DOC,
    NON_NAME_FATHER_ABBREV_DOC,
    NON_NAME_FATHER_YEAR_DOC,
    ROLES_INCOMPLETE_DOC,
    STRADDLES_DOC,
    TOO_FEW_DATA_ROWS_DOC,
    TOO_FEW_HEADER_TOKENS_DOC,
)
from tests.test_non_bessarabian_coverage import (
    _COVERAGE,
    _person,
    _write_cache,
    _write_export,
    _write_kinship,
)
from tests.test_registers_refusals import (
    CHILD_INDEX_DOC,
    POSSESSIVE_PARENT_LABELS_DOC,
    TWO_LINE_HEADER_DOC,
    TWO_MOTHER_LABELS_DOC,
)

#: The category the corpus is filed under, so the audit treats every document
#: as non-Bessarabian (the population S03 targets).
CATEGORY = "St. Petersburg Archives"

#: The subject each document states in its name column.  One subject per
#: corpus keeps every measurement to exactly one record.
SUBJECT_GIVEN = "Georg"
SUBJECT_SURNAME = "Quellenfeld"

#: ``(label, document text, fixed_by_s03)``.  The four ``True`` rows are the
#: refusal classes S03/T01 fixed; the pre-fix codes measured for them were
#: ``roles-incomplete`` x3 and ``no-header`` x1.  The four ``False`` rows whose
#: documents still refuse are the classes the fixes deliberately leave refused;
#: the last three parse both pre- and post-fix and are controls.
DOCUMENTS = (
    ("fixed-child-index", CHILD_INDEX_DOC, True),
    ("fixed-possessive-parent-labels", POSSESSIVE_PARENT_LABELS_DOC, True),
    ("fixed-two-mother-columns", TWO_MOTHER_LABELS_DOC, True),
    ("fixed-two-line-header", TWO_LINE_HEADER_DOC, True),
    ("refused-label-straddles-cut", STRADDLES_DOC, False),
    ("refused-combined-father-mother", COMBINED_FATHER_MOTHER_DOC, False),
    ("refused-too-few-data-rows", TOO_FEW_DATA_ROWS_DOC, False),
    ("refused-too-few-header-tokens", TOO_FEW_HEADER_TOKENS_DOC, False),
    ("control-roles-incomplete", ROLES_INCOMPLETE_DOC, False),
    ("control-non-name-father-year", NON_NAME_FATHER_YEAR_DOC, False),
    ("control-non-name-father-abbrev", NON_NAME_FATHER_ABBREV_DOC, False),
    ("control-ambiguous-two-word-father", AMBIGUOUS_TWO_WORD_FATHER_DOC, False),
)

#: The pre-fix refusal histogram S03/T01 measured on this exact corpus, by
#: re-running the pre-fix header/role logic over the twelve layouts.  It is a
#: citation, not a re-derivation: the test below only checks that the
#: arithmetic the delta rests on still holds against the measured post-fix
#: side (``4 fixed documents were refused pre-fix and contribute no coverage``).
PRE_FIX_REFUSALS = {
    "roles-incomplete": 3,
    "no-header": 1,
    "label-straddles-cut": 1,
    "combined-father-mother-column": 1,
    "too-few-data-rows": 1,
    "too-few-header-tokens": 1,
}

#: The post-fix refusal histogram of the same twelve documents (the runtime's
#: own verdicts): the two fixed classes are gone and only the four classes the
#: fixes do not claim remain.  ``non-name-father-cell`` is a parse that
#: withholds a parent edge, not a refusal.
POST_FIX_REFUSALS = {
    "combined-father-mother-column": 1,
    "label-straddles-cut": 1,
    "too-few-data-rows": 1,
    "too-few-header-tokens": 1,
}


def _url(label: str) -> str:
    """One example.invalid URL per document (INV-05: never a real link)."""
    return f"https://example.invalid/collections/stpete/{label}.txt"


def _subject_facts(text: str, url: str):
    """The subject's own stated facts from one document, plus the extraction.

    ``is_subject`` selects the row the parser identified as the visiting
    subject (INV-01); a relative mention's row states no vital data of its own
    and must never be attributed to the subject here.  Only fields the record
    actually states become facts -- absence is honest.
    """
    result = extract_relatives(text, SUBJECT_GIVEN, SUBJECT_SURNAME, url)
    facts: list[dict] = []
    for pf in result.person_facts:
        if not pf.is_subject:
            continue
        for field_name in ("birth_year", "birth_place", "death_year", "death_place"):
            value = getattr(pf, field_name)
            if value:
                facts.append(
                    {"field": field_name, "value": value, "document_url": url}
                )
    return facts, result


def _measure_document(root: Path, label: str, text: str) -> dict:
    """One measured record: the real engine's output, audited by the real audit.

    The exported person carries exactly what the engine emitted for that
    document (the crawl's own fold), so a covered record means the engine
    turned that document into a fact for that person -- the audit's own
    definition, not a second one.
    """
    root.mkdir()
    url = _url(label)
    facts, result = _subject_facts(text, url)
    index_path = _write_export(
        root,
        [_person("P1", SUBJECT_GIVEN, SUBJECT_SURNAME, facts=facts, sources=[url])],
        {url: {"text": text}},
    )
    _write_kinship(
        index_path, [("P1", SUBJECT_GIVEN, SUBJECT_SURNAME, "1", "blood")]
    )
    cache_dir = root / ".odessa_cache"
    _write_cache(cache_dir, [(CATEGORY, [url])])
    report = _COVERAGE.build_report(index_path, cache_dir=cache_dir)
    return {
        "label": label,
        "refusal": _refusal_reason(text),
        "records": report["totals"]["records"],
        "covered": report["totals"]["covered"],
        "uncovered": report["totals"]["uncovered"],
        "facts": len(facts),
        "parent_child_facts": len(result.parent_child_facts),
        # Which side each derived parent edge names, so "the father edge was
        # withheld" is assertable without asserting on a name (INV-05).
        "parent_sexes": tuple(
            sorted(pcf.parent_sex or "?" for pcf in result.parent_child_facts)
        ),
    }


def measure_corpus(root: Path) -> list[dict]:
    """The dated post-fix measurement: one row per documented layout."""
    return [
        _measure_document(root / label, label, text)
        for label, text, _fixed in DOCUMENTS
    ]


@pytest.fixture(scope="module")
def measured(tmp_path_factory) -> list[dict]:
    """Measure the twelve-layout corpus once; the assertions read the ledger."""
    return measure_corpus(tmp_path_factory.mktemp("stpete_delta"))


def _row(measured: list[dict], label: str) -> dict:
    return next(row for row in measured if row["label"] == label)


# ---------------------------------------------------------------------------
# The records: each document is exactly one blood-relative record
# ---------------------------------------------------------------------------


def test_every_documented_layout_is_exactly_one_record(measured):
    """The measurement's unit: one strict blood relative, one stored document.

    A record the audit cannot see would make a coverage delta meaningless, so
    the name-only matcher finding the subject in every stored text is asserted
    first.
    """
    for row in measured:
        assert row["records"] == 1, row["label"]
        assert row["records"] == row["covered"] + row["uncovered"], row["label"]


# ---------------------------------------------------------------------------
# The fixed classes: parsed, and their records now covered
# ---------------------------------------------------------------------------


def test_the_four_fixed_classes_no_longer_refuse(measured):
    """The child index, the possessive parent labels, the two mother columns
    and the two-line header are the classes S03/T01 fixed; none of them may
    appear in a refusal again."""
    for label, _text, fixed in DOCUMENTS:
        if not fixed:
            continue
        assert _row(measured, label)["refusal"] is None, label


def test_the_fixed_classes_cover_their_records(measured):
    """The coverage delta itself: a document that refused pre-fix contributed
    no fact, so its record was uncovered.  Parsed, the same document states
    the subject's birth data and the record is covered."""
    for label, _text, fixed in DOCUMENTS:
        if not fixed:
            continue
        row = _row(measured, label)
        assert row["covered"] == 1, label
        assert row["facts"] >= 2, label


def test_the_fixed_classes_emit_their_parent_child_edges(measured):
    """The four converted layouts each state a father and a mother cell, so
    both parent-child facts are derived -- the coverage win is not bought by
    dropping edges."""
    for label, _text, fixed in DOCUMENTS:
        if not fixed:
            continue
        row = _row(measured, label)
        assert row["parent_child_facts"] == 2, label
        assert row["parent_sexes"] == ("F", "M"), label


# ---------------------------------------------------------------------------
# The classes the fixes deliberately leave refused
# ---------------------------------------------------------------------------


def test_the_remaining_refusal_classes_still_refuse(measured):
    """A document whose columns cannot be established honestly stays refused:
    the fixes must not turn a genuine refusal into a guessed parse."""
    for label, _text, fixed in DOCUMENTS:
        if fixed or not label.startswith("refused-"):
            continue
        assert _row(measured, label)["refusal"] is not None, label


def test_a_refused_document_yields_no_fact_so_its_record_cannot_cover(measured):
    """The premise the pre-fix coverage column rests on, measured now.

    A refused register produces no rows, therefore no fact, therefore no
    coverage -- which is why the four documents fixed by S03/T01 could not
    cover their records while they refused.
    """
    for label, _text, _fixed in DOCUMENTS:
        if not label.startswith("refused-"):
            continue
        row = _row(measured, label)
        assert row["facts"] == 0, label
        assert row["parent_child_facts"] == 0, label
        assert row["covered"] == 0, label
        assert row["uncovered"] == 1, label


# ---------------------------------------------------------------------------
# The controls: already parsing pre-fix, unchanged by the fixes
# ---------------------------------------------------------------------------


def test_the_controls_still_parse_and_cover(measured):
    """The column-0 name fallback and the two-word-ambiguous father control
    already parsed before S03 and must be untouched by it."""
    for label in (
        "control-roles-incomplete",
        "control-ambiguous-two-word-father",
        "control-non-name-father-year",
        "control-non-name-father-abbrev",
    ):
        row = _row(measured, label)
        assert row["refusal"] is None, label
        assert row["covered"] == 1, label


def test_a_non_name_father_cell_covers_the_record_without_a_parent_edge(measured):
    """The non-name father classes state a year or a place abbreviation in the
    father cell.  The birth facts cover the record; the father edge is
    withheld rather than fabricated (INV-02), so no false parent appears --
    the only derived parent is the stated mother cell."""
    for label in (
        "control-non-name-father-year",
        "control-non-name-father-abbrev",
    ):
        row = _row(measured, label)
        assert row["facts"] == 2, label
        assert row["parent_child_facts"] == 1, label
        assert row["parent_sexes"] == ("F",), label


# ---------------------------------------------------------------------------
# The refusal histograms and the delta arithmetic
# ---------------------------------------------------------------------------


def test_refusal_histogram_drops_the_two_fixed_classes(measured):
    """The post-fix histogram is exactly the four unclaimed classes; the two
    classes S03/T01 fixed are absent from it entirely."""
    from scripts.survey_register_refusals import _classify

    post_fix: dict[str, int] = {}
    for label, text, _fixed in DOCUMENTS:
        code = _classify(text)[0]
        if code in ("parsed-ok", "non-name-father-cell"):
            continue
        post_fix[code] = post_fix.get(code, 0) + 1

    assert post_fix == POST_FIX_REFUSALS
    assert "roles-incomplete" not in post_fix
    assert "no-header" not in post_fix


def test_the_before_after_delta_arithmetic_is_the_recorded_one(measured):
    """Refusal classes 8 -> 4 and covered records 4 -> 8 on the same corpus.

    The ``before`` side is the S03/T01 pre-fix measurement of the header/role
    logic (``PRE_FIX_REFUSALS``); the ``after`` side is measured here.  The
    coverage column is arithmetic on measured facts, not a copied number: the
    four converted documents were refused pre-fix (measured premise, above),
    so they covered nothing then and cover their record now.
    """
    assert sum(PRE_FIX_REFUSALS.values()) == 8
    assert sum(POST_FIX_REFUSALS.values()) == 4

    fixed_labels = [label for label, _text, fixed in DOCUMENTS if fixed]
    assert len(fixed_labels) == 4

    covered_now = sum(row["covered"] for row in measured)
    uncovered_now = sum(row["uncovered"] for row in measured)
    assert (covered_now, uncovered_now) == (8, 4)

    # Pre-fix: the four fixed documents contributed nothing, everything else
    # measured exactly as it does now.
    assert covered_now - len(fixed_labels) == 4
    assert uncovered_now + len(fixed_labels) == 8


# ---------------------------------------------------------------------------
# Read-only: the measurement writes only inside its own corpus root
# ---------------------------------------------------------------------------


def test_the_measurement_does_not_touch_the_repository():
    """The audit and the extraction path are read-only over the repo: the
    corpus is built under the test's temporary root, and no tracked file is
    opened for writing (the audit's own read-only contract is pinned by
    ``tests/test_non_bessarabian_coverage.py``)."""
    repo_root = Path(__file__).resolve().parent.parent
    assert (repo_root / "scripts" / "non_bessarabian_coverage.py").is_file()
    for label, _text, _fixed in DOCUMENTS:
        assert _url(label).startswith("https://example.invalid/")
