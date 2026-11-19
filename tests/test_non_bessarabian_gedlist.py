"""GEDLIST sigil-list parser and projection tests (M054/S02/T02).

A GEDLIST document is a village list: the legend line
``* = Born, + = Died, c = Christened, b = Buried`` followed by one person per
row, with the sigils themselves as the delimiter (docs/vital_record_formats.md
section 2).  ``parse_document`` reads one record per data row and
``non_bessarabian_candidates`` projects *only the crawl subject's* row into a
birth/death ``PersonFact`` (INV-01).

Three contracts are pinned here:

* **Segmentation.**  The first ``*`` value is the birth date and the second the
  birth place (GEDCOM DATE precedes PLAC); likewise for ``+`` and death.  Zero
  sigils is a name-only row; one sigil is a date-only birth.  A row the
  splitter cannot segment cleanly -- a trailing/adjacent/glued sigil, an empty
  value, or a third ``*``/``+`` -- refuses the whole document with
  ``gedlist-sigils-unreliable``: a half-read row is never trusted, matching
  EWZ's all-or-nothing contract.
* **No inferred edges.**  The document states no parents and no spouse, so the
  parser sets no father/mother/spouse/child field and the projection emits no
  parent-child or marriage fact.
* **INV-02.**  A truncated name is emitted verbatim and matches only itself,
  never a fuzzy neighbour.

The fixture is synthetic per INV-05: surnames and given names come from the
committed synthetic pool (``scripts/scan_personal_data.py``) and the places are
the invented ``Testdorf`` / ``Alt Arcis`` / ``Neu Arcis`` used across the
suite.  ``c`` (christened) and ``b`` (buried) are out of scope per the survey's
recoverable set (birth/death) and the parser leaves them unread; rows here use
``*``/``+`` only.
"""

from __future__ import annotations

import pytest

from odessa_tool import non_bessarabian as nb
from odessa_tool.non_bessarabian import DocumentFormat

#: The crawled document's URL is provenance only; it never selects the format.
GEDLIST_URL = "https://example.invalid/gedcom/list/link/klos1.txt"

#: The legend every GEDLIST document in this family carries.  Detection needs
#: both signatures (``* = Born`` and ``+ = Died``) inside the scan window.
GEDLIST_LEGEND = "* = Born, + = Died, c = Christened, b = Buried"

#: Six data rows, each a different shape the parser must survive:
#:
#: 0. full row -- year-only birth and death, both places stated;
#: 1. full row -- day/month dates keep their precision on both ends;
#: 2. birth-only row with a year-only date (no ``+`` sigils at all);
#: 3. full row -- another year-only pair, so a birth-only row is not the only
#:    shape that omits a value;
#: 4. bare name-only row -- zero sigils, every date/place field None;
#: 5. truncated name (``Christian`` for ``Christiana``, docs section 3b: no
#:    ellipsis, no repair) with a day/month birth and no death.
GEDLIST_ROWS = [
    "Mustermann, Anna * 1807 * Testdorf + 1884 + Testdorf",
    "Mueller, Johann * 4 Apr 1817 * Testdorf + 20 Aug 1817 + Testdorf",
    "Weber, Maria * 1862 * Alt Arcis",
    "Adler, Karl * 1833 * Neu Arcis + 1899 + Neu Arcis",
    "Vogt, Christian",
    "Kessler, Christian * 2 Feb 1890 * Testdorf",
]

GEDLIST_TEXT = "\n".join(
    ["Testdorf Village List", "", GEDLIST_LEGEND, "", *GEDLIST_ROWS]
) + "\n"


def _records_by_name(text: str = GEDLIST_TEXT):
    parsed = nb.parse_document(text, GEDLIST_URL)
    assert parsed.refusal_reason is None
    return {record.name: record for record in parsed.records}


# ---------------------------------------------------------------------------
# Parsing: one record per data row, with the row's own birth/death facts
# ---------------------------------------------------------------------------


def test_gedlist_document_parses_into_one_record_per_data_row():
    parsed = nb.parse_document(GEDLIST_TEXT, GEDLIST_URL)

    assert parsed.format is DocumentFormat.GEDLIST
    assert parsed.refusal_reason is None
    assert [record.name for record in parsed.records] == [
        "Mustermann, Anna",
        "Mueller, Johann",
        "Weber, Maria",
        "Adler, Karl",
        "Vogt, Christian",
        "Kessler, Christian",
    ]
    assert [record.row_index for record in parsed.records] == list(
        range(len(GEDLIST_ROWS))
    )
    assert all(record.kind == "birth" for record in parsed.records)
    assert all(record.role == "person" for record in parsed.records)


def test_full_row_reads_birth_and_death_dates_and_places():
    """Year-only birth and death: the first ``*`` value is the date and the
    second the place, and the ``+`` pair reads the same way."""
    anna = _records_by_name()["Mustermann, Anna"]
    assert (anna.birth_date, anna.birth_place) == ("1807", "Testdorf")
    assert (anna.death_date, anna.death_place) == ("1884", "Testdorf")


def test_day_month_dates_keep_their_precision_on_both_sigils():
    johann = _records_by_name()["Mueller, Johann"]
    assert (johann.birth_date, johann.birth_place) == ("4 Apr 1817", "Testdorf")
    assert (johann.death_date, johann.death_place) == ("20 Aug 1817", "Testdorf")


def test_birth_only_row_leaves_death_unset():
    """A row with no ``+`` sigil is a birth-only record; it never borrows a
    death from a neighbouring row."""
    maria = _records_by_name()["Weber, Maria"]
    assert (maria.birth_date, maria.birth_place) == ("1862", "Alt Arcis")
    assert (maria.death_date, maria.death_place) == (None, None)


def test_name_only_row_yields_a_record_with_all_four_fields_none():
    """Zero sigils is a person with no stated dates -- the row still exists
    (the document says they lived) but nothing is invented for it."""
    christian = _records_by_name()["Vogt, Christian"]
    assert (
        christian.birth_date,
        christian.birth_place,
        christian.death_date,
        christian.death_place,
    ) == (None, None, None, None)


def test_every_record_keeps_its_verbatim_row_as_evidence():
    for raw, record in zip(GEDLIST_ROWS, nb.parse_document(GEDLIST_TEXT, GEDLIST_URL).records):
        assert record.raw_line == raw


# ---------------------------------------------------------------------------
# No inferred parent-child or marriage edges
# ---------------------------------------------------------------------------


def test_no_record_states_a_parent_or_a_spouse():
    parsed = nb.parse_document(GEDLIST_TEXT, GEDLIST_URL)
    for record in parsed.records:
        assert record.father is None
        assert record.mother is None
        assert record.spouse is None
        assert record.child is None
        assert record.sex is None


@pytest.mark.parametrize(
    "given, surname",
    [
        ("Anna", "Mustermann"),
        ("Johann", "Mueller"),
        ("Maria", "Weber"),
        ("Karl", "Adler"),
    ],
)
def test_gedlist_rows_never_emit_parent_child_or_marriage_facts(given, surname):
    result = nb.non_bessarabian_candidates(GEDLIST_TEXT, given, surname, GEDLIST_URL)

    assert result.format is DocumentFormat.GEDLIST
    assert result.refusal_reason is None
    assert result.parent_child_facts == []
    assert result.marriages == []


# ---------------------------------------------------------------------------
# Projection: subject-relative facts with row-level evidence (INV-01)
# ---------------------------------------------------------------------------


def test_projection_emits_the_subjects_birth_and_death_with_evidence():
    result = nb.non_bessarabian_candidates(
        GEDLIST_TEXT, "Johann", "Mueller", GEDLIST_URL
    )

    assert len(result.person_facts) == 1
    fact = result.person_facts[0]
    assert fact.raw_name == "Mueller, Johann"
    assert fact.is_subject is True
    assert (fact.birth_year, fact.birth_place) == ("1817", "Testdorf")
    assert (fact.death_year, fact.death_place) == ("1817", "Testdorf")
    assert fact.document_url == GEDLIST_URL
    # Row-level provenance: every stated field cites the document's own line.
    row = GEDLIST_ROWS[1]
    assert fact.evidence["birth_year"] == row
    assert fact.evidence["birth_place"] == row
    assert fact.evidence["death_year"] == row
    assert fact.evidence["death_place"] == row


def test_projection_leaves_death_unset_when_the_row_states_none():
    result = nb.non_bessarabian_candidates(
        GEDLIST_TEXT, "Maria", "Weber", GEDLIST_URL
    )

    assert len(result.person_facts) == 1
    fact = result.person_facts[0]
    assert (fact.birth_year, fact.birth_place) == ("1862", "Alt Arcis")
    assert (fact.death_year, fact.death_place) == (None, None)
    assert "death_year" not in fact.evidence
    assert "death_place" not in fact.evidence
    assert fact.evidence["birth_year"] == GEDLIST_ROWS[2]


def test_projection_emits_only_the_subjects_own_row():
    result = nb.non_bessarabian_candidates(
        GEDLIST_TEXT, "Anna", "Mustermann", GEDLIST_URL
    )

    assert [fact.raw_name for fact in result.person_facts] == ["Mustermann, Anna"]
    assert result.person_facts[0].is_subject is True


def test_a_stranger_in_the_document_emits_nothing():
    """INV-01: rows about other people are never replayed as the subject's
    facts, including when the subject is absent from the document entirely."""
    result = nb.non_bessarabian_candidates(
        GEDLIST_TEXT, "Lydia", "Farnwald", GEDLIST_URL
    )

    assert result.format is DocumentFormat.GEDLIST
    assert result.refusal_reason is None
    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.marriages == []


# ---------------------------------------------------------------------------
# Fail closed: a named refusal and no facts
# ---------------------------------------------------------------------------

#: Each row is one segmentation failure the parser must not half-read:
#: a trailing sigil, an empty value between two sigils, a sigil glued to its
#: value (so the splitter cannot see it), and a third ``*``/``+``.  The last
#: entry mixes extra sigils across both sexes.
BAD_SIGIL_ROWS = [
    "Mustermann, Anna * 1807 * Testdorf +",              # trailing sigil
    "Mustermann, Anna * 1807 *  * Testdorf",             # empty value
    "Mustermann, Anna * 1807* Testdorf",                 # sigil glued to value
    "Mustermann, Anna * 1 * 2 * 3",                      # a third ``*``
    "Mustermann, Anna + 1 + 2 + 3",                      # a third ``+``
    "Mustermann, Anna * 1 + 2 * 3 + 4 * 5 + 6",          # three of each
]


@pytest.mark.parametrize("bad_row", BAD_SIGIL_ROWS)
def test_rows_that_cannot_be_segmented_refuse_by_name(bad_row):
    text = "\n".join(
        ["Testdorf Village List", "", GEDLIST_LEGEND, "", GEDLIST_ROWS[0], bad_row]
    ) + "\n"

    parsed = nb.parse_document(text, GEDLIST_URL)

    assert parsed.format is DocumentFormat.GEDLIST
    assert parsed.records == ()
    assert parsed.refusal_reason == nb.REFUSAL_GEDLIST_SIGILS
    assert parsed.refusal_reason == "gedlist-sigils-unreliable"
    # Document-deterministic, so the parsed cache may keep the refusal.
    assert parsed.refusal_reason not in nb._UNCACHEABLE_REFUSALS


@pytest.mark.parametrize("bad_row", BAD_SIGIL_ROWS)
def test_a_refused_document_emits_no_facts(bad_row):
    """The seam carries the refusal through and produces nothing -- not even
    for the well-formed row that precedes the bad one."""
    text = "\n".join(
        ["Testdorf Village List", "", GEDLIST_LEGEND, "", GEDLIST_ROWS[0], bad_row]
    ) + "\n"

    result = nb.non_bessarabian_candidates(
        text, "Anna", "Mustermann", GEDLIST_URL
    )

    assert result.format is DocumentFormat.GEDLIST
    assert result.refusal_reason == "gedlist-sigils-unreliable"
    assert result.person_facts == []
    assert result.parent_child_facts == []
    assert result.marriages == []


# ---------------------------------------------------------------------------
# INV-02: a truncated name is a distinct person, never a fuzzy match
# ---------------------------------------------------------------------------


def test_truncated_name_is_emitted_verbatim():
    records = _records_by_name()
    # The sixth row carries "Kessler, Christian", the column-edge truncation
    # of "Christiana" (docs section 3b: no ellipsis, no repair).
    assert "Kessler, Christian" in records
    assert records["Kessler, Christian"].birth_date == "2 Feb 1890"


def test_truncated_name_is_never_fuzzy_merged_with_the_full_name():
    """INV-02: merging two real people is worse than leaving duplicates, so
    the truncated spelling matches only itself."""
    truncated = nb.non_bessarabian_candidates(
        GEDLIST_TEXT, "Christiana", "Kessler", GEDLIST_URL
    )
    assert truncated.person_facts == []

    exact = nb.non_bessarabian_candidates(
        GEDLIST_TEXT, "Christian", "Kessler", GEDLIST_URL
    )
    assert [fact.raw_name for fact in exact.person_facts] == ["Kessler, Christian"]
