"""Tests for the OTHERH one-off layout parsers (M071/S01/T01).

``docs/vital_record_formats.md`` measured the ``OTHERH`` bucket as "~25
mutually incompatible layouts" and the survey's own advice was not to build
for them.  This battery pins the two layouts that *do* have a grammar, the
persons-and-edges row model, and the INV-03 gate shape:

* **glueckbm** -- the six-band parent-and-couple index.  Its column grammar
  stays in ``non_bessarabian._parse_glueckbm_records`` (M055/S04); this module
  reuses it and lifts it into persons and edges.  ``test_glueckbm_records_
  match_the_registered_grammar`` is the drift guard between the two views.
* **kobbess** -- the two-line husband/wife index (the survey's
  "husband/wife index where each record is two lines").  Its geometry is its
  own: the hybrid splitter's cuts come from the husband header, and the wife
  line reads the same fixed-width bands with its indent absorbed by the name
  band.  ``registers._column_cuts`` cannot be reused verbatim here, because
  its row predicate (``Surname, Given`` at column 0) finds neither the
  indented wife lines nor kobbess1's ``?`` husband cells -- so the module
  implements the same hybrid idea over this layout's real row definition, and
  the first test below pins the recovered bands rather than assuming them
  (the M044/MEM582 non-vacuity guard).

The fixtures are synthetic and fixed-width, every name is from the committed
synthetic pool and every place is invented (``Testdorf``, ``Alt Arcis``,
``Neu Arcis``), so INV-05's fixture-shape audit is satisfied by construction.

The review gate is the other load-bearing contract pinned here: a
relationship edge becomes a ``CandidateFact`` and never a graph fact (D208),
while a person fact is emitted only for the layout whose row *is* about its
person (kobbess) and only for the crawl subject (INV-01).  The glueckbm
layout keeps its M055 shape -- zero person facts -- because its DATE/PLACE
cells are part of the parent-child claim, not a fact about a reviewed
person.
"""

from __future__ import annotations

import inspect
import logging

import pytest

from odessa_tool import non_bessarabian as nb
from odessa_tool import parsers_otherh as otherh
from odessa_tool import registers
from odessa_tool.candidate_facts import CandidateFact, candidate_stable_id
from odessa_tool.parsers_otherh import (
    OTHERH_FORMAT,
    REFUSAL_AMBIGUOUS_HEADER,
    REFUSAL_CONFLICTING_HEADERS,
    REFUSAL_GLUECKBM_COLUMNS,
    REFUSAL_GLUECKBM_SECTIONS,
    REFUSAL_KOBBESS_COLUMNS,
    REFUSAL_KOBBESS_SECTIONS,
    REFUSAL_OTHERH_LAYOUT,
    OtherHEdge,
    OtherHLayout,
    OtherHPerson,
)

#: Provenance only; the format/layout is never selected from the URL.
GLUECKBM_URL = "https://example.invalid/stpete/gluc/link/glueckbm.txt"
KOBBESS_URL = "https://example.invalid/bess/koblenz/link/kobbess1.txt"

# ---------------------------------------------------------------------------
# The synthetic glueckbm fixture: six fixed-width bands
# ---------------------------------------------------------------------------

GLUECKBM_HEADER = (
    "FATHER (GROOM)".ljust(34)
    + "MOTHER (BRIDE)".ljust(34)
    + "CHILD (MARRIAGE)".ljust(22)
    + "DATE".ljust(16)
    + "PLACE".ljust(15)
    + "SOURCE"
)


def _glueckbm_row(father, mother, child, date, place, source):
    """One data row in the six fixed-width bands the header declares."""
    return (
        father.ljust(34)
        + mother.ljust(34)
        + child.ljust(22)
        + date.ljust(16)
        + place.ljust(15)
        + source
    )


#: Seven rows: four birth rows (so the hybrid splitter has its five-row
#: floor), one marriage row carrying the document's own sentinel, one row
#: whose child cell names nobody (a stillbirth descriptor -- the published
#: file has 550 of them), and one row whose child repeats the father's name
#: (the "a person is not their own parent" shape the gates reject).
GLUECKBM_ROWS = [
    ("Mustermann, Karl", "Mueller, Anna", "Elisabeth", "1 Jan 1900", "Testdorf", "1/2"),
    ("Weber, Johann", "Adler, Maria", "Karl", "2 Feb 1901", "Alt Arcis", "1/3"),
    ("Kessler, Sterbweiderich", "Vogt, Christiana", "Anna", "3 Mar 1902", "Neu Arcis", "2/4"),
    ("Rehberg, Wilhelm", "Mustermann, Magdalena", "Johann", "4 Apr 1903", "Testdorf", "2/5"),
    ("Mustermann, Karl", "Mueller, Anna", "--- marriage ---", "5 May 1925", "Testdorf", "3/6"),
    ("Adler, Karl", "Weber, Elisabeth", "stillborn son", "6 Jun 1904", "Testdorf", "3/7"),
    ("Kessler, Georg", "Adler, Anna", "Georg", "7 Jul 1905", "Testdorf", "4/8"),
]

GLUECKBM_BODY = [_glueckbm_row(*row) for row in GLUECKBM_ROWS]

GLUECKBM_TEXT = "\n".join(
    ["Testdorf Parent Index", "", GLUECKBM_HEADER, "", *GLUECKBM_BODY]
) + "\n"

#: A glueckbm-shaped header whose father and mother labels merge into one
#: token (a single space between them).  Detection still claims the bucket
#: (the three role words are present), but the six bands cannot be
#: established, so the parser must refuse rather than read misaligned people.
GLUECKBM_MERGED_HEADER = (
    "FATHER (GROOM) MOTHER (BRIDE)".ljust(68)
    + "CHILD".ljust(22)
    + "DATE".ljust(16)
    + "PLACE".ljust(15)
    + "SOURCE"
)
GLUECKBM_MERGED_TEXT = "\n".join(
    ["Testdorf Parent Index", "", GLUECKBM_MERGED_HEADER, "", *GLUECKBM_BODY]
) + "\n"

#: A standalone dashed section rule opens a second section under the same
#: geometry.  The row kind would be a guess, so the parser refuses.
GLUECKBM_SECTION_RULE_TEXT = (
    "\n".join(["Testdorf Parent Index", "", GLUECKBM_HEADER, "", *GLUECKBM_BODY])
    + "\n--- marriage ---\n"
    + GLUECKBM_BODY[0]
    + "\n"
)

#: The same header twice inside the detection window: a section compilation.
GLUECKBM_REPEATED_HEADER_TEXT = (
    "\n".join(["Testdorf Parent Index", "", GLUECKBM_HEADER, "", *GLUECKBM_BODY])
    + "\n"
    + GLUECKBM_HEADER
    + "\n"
    + GLUECKBM_BODY[0]
    + "\n"
)

# ---------------------------------------------------------------------------
# The synthetic kobbess fixture: the two-line husband/wife index
# ---------------------------------------------------------------------------

KOBBESS_HUSBAND_HEADER = (
    "Husband Last, First".ljust(34)
    + "Born".ljust(8)
    + "Birthplace".ljust(36)
    + "Film Film/It".ljust(18)
    + "Village".ljust(18)
    + "Remarks"
)
KOBBESS_WIFE_HEADER = (
    " Wife Last, First".ljust(34) + "Born".ljust(8) + "Birthplace"
)


def _kobbess_husband(name, born, birthplace, film="", item="", village="", remarks=""):
    """One husband line: name at column 0, the rest in the fixed-width bands."""
    return (
        name.ljust(34)
        + born.ljust(8)
        + birthplace.ljust(36)
        + f"{film} {item}".ljust(18)
        + village.ljust(18)
        + remarks
    )


def _kobbess_wife(name, born, birthplace):
    """One wife line: the name band is indented by one space."""
    return " " + name.ljust(33) + born.ljust(8) + birthplace


#: Seven records, one per shape the layout states: a plain couple, a couple
#: the file prints twice (the index really does duplicate rows -- the
#: projection must still yield one claim), a husband whose page was
#: unreadable (the ``?`` placeholder, the kobbess1 shape), a wife whose page
#: was unreadable, a couple whose two cells resolve to one identity (the
#: gate's "a person is not their own spouse"), and an uncertain year
#: (``1888?``) kept verbatim.
KOBBESS_RECORDS = [
    (
        ("Rehberg, Karl", "1855", "Testdorf", "19", "R57neu/1", "Testdorf"),
        ("Mueller, Rosine", "1850", "Alt Arcis"),
    ),
    (
        ("Mustermann, Johann", "1886", "Testdorf", "19", "R57neu/2", "Testdorf"),
        ("Weber, Magdalena", "1886", "Testdorf"),
    ),
    (
        ("Mustermann, Johann", "1886", "Testdorf", "19", "R57neu/2", "Testdorf"),
        ("Weber, Magdalena", "1886", "Testdorf"),
    ),
    (
        ("Adler, Karl", "", "Testdorf", "7", "R57neu/3", "Alt Arcis"),
        ("?", "", ""),
    ),
    (
        ("?", "1870", "Testdorf", "8", "R57neu/4", "Testdorf"),
        ("Adler, Maria", "1872", "Testdorf"),
    ),
    (
        ("Vogt, Christian", "", ""),
        ("Vogt, Christian", "", ""),
    ),
    (
        ("Kessler, Sterbweiderich", "1888?", "Testdorf", "9", "R57neu/5", "Testdorf"),
        ("Vogt, Christiana", "1880", "Neu Arcis"),
    ),
]

KOBBESS_BODY = [
    line
    for husband, wife in KOBBESS_RECORDS
    for line in (_kobbess_husband(*husband), _kobbess_wife(*wife))
]

KOBBESS_TEXT = "\n".join(
    [
        "Testdorf Exodus Index",
        "",
        KOBBESS_HUSBAND_HEADER,
        KOBBESS_WIFE_HEADER,
        *KOBBESS_BODY,
    ]
) + "\n"

#: Four record lines are below the five-row floor, so the bands cannot be
#: established: the document refuses rather than guessing.
KOBBESS_TOO_SHORT_TEXT = "\n".join(
    [
        "Testdorf Exodus Index",
        "",
        KOBBESS_HUSBAND_HEADER,
        KOBBESS_WIFE_HEADER,
        *KOBBESS_BODY[:4],
    ]
) + "\n"

#: A standalone dashed section rule switches row semantics; the parser cannot
#: establish the boundary and refuses.
KOBBESS_SECTION_RULE_TEXT = "\n".join(
    [
        "Testdorf Exodus Index",
        "",
        KOBBESS_HUSBAND_HEADER,
        KOBBESS_WIFE_HEADER,
        *KOBBESS_BODY,
        "--- marriage ---",
        _kobbess_husband("Mustermann, Johann", "1880", "Testdorf"),
        _kobbess_wife("Weber, Magdalena", "1881", "Testdorf"),
    ]
) + "\n"

#: The husband header twice inside the detection window is a section
#: compilation, refused with the registry's own word.
KOBBESS_REPEATED_HEADER_TEXT = "\n".join(
    [
        "Testdorf Exodus Index",
        "",
        KOBBESS_HUSBAND_HEADER,
        KOBBESS_WIFE_HEADER,
        *KOBBESS_BODY,
        KOBBESS_HUSBAND_HEADER,
        _kobbess_husband("Mustermann, Johann", "1880", "Testdorf"),
        _kobbess_wife("Weber, Magdalena", "1881", "Testdorf"),
    ]
) + "\n"

#: A husband header whose first label writes across the first data cut: the
#: bands found are not the bands the file has, so the document refuses.
KOBBESS_STRADDLING_HEADER = (
    "Husband Last, First With Many Extra Names".ljust(42)
    + "Born".ljust(8)
    + "Birthplace".ljust(36)
    + "Film Film/It".ljust(18)
    + "Village".ljust(18)
    + "Remarks"
)
KOBBESS_STRADDLING_TEXT = "\n".join(
    [
        "Testdorf Exodus Index",
        "",
        KOBBESS_STRADDLING_HEADER,
        KOBBESS_WIFE_HEADER,
        *KOBBESS_BODY,
    ]
) + "\n"

#: The husband header without the wife header: the second half of the row
#: grammar is missing, so this is not the two-line layout at all.
KOBBESS_HUSBAND_ONLY_TEXT = "\n".join(
    ["Testdorf Exodus Index", "", KOBBESS_HUSBAND_HEADER, *KOBBESS_BODY]
) + "\n"

#: A columnar table no layout claims -- the OTHERH bucket's other ~23
#: tables.  This module has no grammar for it, so it refuses.
UNKNOWN_COLUMNAR_TEXT = """\
Testdorf Household Index

House No    Family    Persons    Notes

12          one       3          note
13          two       4          note
14          three     2          note
15          four      5          note
16          five      1          note
"""

PROSE_TEXT = """\
Testdorf Parish History

The parish was founded in the eighteenth century. Its registers were kept
by the local pastor and later copied into the district archive. No table of
names follows this paragraph.
"""


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def test_detects_glueckbm_from_its_own_header():
    detection = otherh.detect_otherh_layout(GLUECKBM_TEXT)
    assert detection.layout is OtherHLayout.GLUECKBM
    assert detection.header_line_index == 2
    assert detection.secondary_header_line_index is None
    assert detection.reason is None


def test_detects_kobbess_from_its_two_line_header():
    detection = otherh.detect_otherh_layout(KOBBESS_TEXT)
    assert detection.layout is OtherHLayout.KOBBESS
    assert detection.header_line_index == 2
    assert detection.secondary_header_line_index == 3
    assert detection.reason is None


def test_detection_takes_no_url():
    """Content only: the signature is the whole contract (the survey's rule)."""
    assert list(inspect.signature(otherh.detect_otherh_layout).parameters) == ["text"]


@pytest.mark.parametrize("text", [None, "", "   \n  \n"])
def test_empty_document_is_not_a_layout(text):
    detection = otherh.detect_otherh_layout(text)
    assert detection.layout is None
    assert detection.reason == "empty-document"


@pytest.mark.parametrize("text", [PROSE_TEXT, UNKNOWN_COLUMNAR_TEXT])
def test_non_layout_documents_refuse_with_the_bucket_reason(text):
    detection = otherh.detect_otherh_layout(text)
    assert detection.layout is None
    assert detection.reason == REFUSAL_OTHERH_LAYOUT


def test_husband_header_without_wife_header_is_not_the_two_line_layout():
    detection = otherh.detect_otherh_layout(KOBBESS_HUSBAND_ONLY_TEXT)
    assert detection.layout is None
    assert detection.reason == REFUSAL_OTHERH_LAYOUT


def test_one_document_claiming_two_layouts_is_ambiguous():
    text = GLUECKBM_TEXT + "\n" + KOBBESS_HUSBAND_HEADER + "\n" + KOBBESS_WIFE_HEADER + "\n"
    detection = otherh.detect_otherh_layout(text)
    assert detection.layout is None
    assert detection.reason == REFUSAL_AMBIGUOUS_HEADER


def test_the_same_header_twice_is_a_section_compilation():
    detection = otherh.detect_otherh_layout(GLUECKBM_REPEATED_HEADER_TEXT)
    assert detection.layout is None
    assert detection.reason == REFUSAL_CONFLICTING_HEADERS
    kobbess = otherh.detect_otherh_layout(KOBBESS_REPEATED_HEADER_TEXT)
    assert kobbess.layout is None
    assert kobbess.reason == REFUSAL_CONFLICTING_HEADERS


# ---------------------------------------------------------------------------
# glueckbm: geometry, persons and edges
# ---------------------------------------------------------------------------


def test_glueckbm_fixture_recovers_its_six_bands():
    """Assert the fixture's geometry instead of trusting it (non-vacuity).

    If the fixture drifts (a wider name, a missing gutter) the parser's
    ``_column_cuts`` would still return *something* and the behaviour tests
    could pass while reading misaligned cells.  Pinning the recovered labels
    proves every band stayed whole.
    """
    cuts, labels = registers._column_cuts(GLUECKBM_HEADER, GLUECKBM_BODY)
    assert labels == [
        "FATHER (GROOM)",
        "MOTHER (BRIDE)",
        "CHILD (MARRIAGE)",
        "DATE",
        "PLACE",
        "SOURCE",
    ]
    assert cuts == [0, 34, 68, 90, 106, 121]


def test_glueckbm_birth_row_states_two_parents_and_a_child():
    records = otherh.parse_glueckbm_records(GLUECKBM_TEXT)
    birth = records[0]
    assert birth.kind == "birth"
    assert [person.role for person in birth.persons] == ["father", "mother", "child"]
    assert [person.sex for person in birth.persons] == ["M", "F", None]
    father, mother, child = birth.persons
    assert father.name == "Mustermann, Karl"
    assert mother.name == "Mueller, Anna"
    # The child cell prints a given name only; the row's own convention
    # implies the father's surname (docs section 71 / L282).
    assert child.name == "Mustermann, Elisabeth"
    assert child.birth_date == "1 Jan 1900"
    assert child.birth_place == "Testdorf"
    # One claim per parent, anchored on the parent so direction survives.
    assert [(edge.kind, edge.role, edge.anchor, edge.relative) for edge in birth.edges] == [
        ("parent-child", "father", "Mustermann, Karl", "Mustermann, Elisabeth"),
        ("parent-child", "mother", "Mueller, Anna", "Mustermann, Elisabeth"),
    ]
    assert birth.notes == ()


def test_glueckbm_child_surname_is_implied_by_the_father_cell():
    """A cell that states its own surname is used verbatim, never repaired."""
    child = next(
        person
        for record in otherh.parse_glueckbm_records(GLUECKBM_TEXT)
        for person in record.persons
        if person.role == "child" and "Karl" in person.name
    )
    assert child.name == "Weber, Karl"  # from the father's stated surname


def test_glueckbm_marriage_row_states_the_couple_and_the_event():
    records = otherh.parse_glueckbm_records(GLUECKBM_TEXT)
    marriage = next(record for record in records if record.kind == "marriage")
    assert [person.role for person in marriage.persons] == ["groom", "bride"]
    assert [person.name for person in marriage.persons] == [
        "Mustermann, Karl",
        "Mueller, Anna",
    ]
    assert len(marriage.edges) == 1
    edge = marriage.edges[0]
    assert (edge.kind, edge.role) == ("marriage", "spouse")
    assert (edge.event_date, edge.event_place) == ("5 May 1925", "Testdorf")


def test_glueckbm_row_whose_child_names_nobody_is_skipped():
    """A stillbirth descriptor is not an endpoint, so the row emits no record."""
    records = otherh.parse_glueckbm_records(GLUECKBM_TEXT)
    assert all(
        person.name != "stillborn son"
        for record in records
        for person in record.persons
    )
    # Seven fixture rows: one row's child names nobody, so six records remain.
    assert len(records) == 6


def test_glueckbm_records_match_the_registered_grammar():
    """Drift guard: the persons view and the registry's rows stay in step.

    The column grammar has one home (``non_bessarabian``); this module reuses
    it.  Pinning row-for-row equivalence means a future change to either side
    cannot silently re-read the richest document in the bucket differently.
    The grammar itself emits a row whose child cell names nobody (docs
    section 71: 550 of them in the published file); the persons view skips
    it, exactly as the grammar's own projection does, so the comparison is
    over the rows either view can name.
    """
    base = [
        record
        for record in nb._parse_glueckbm_records(GLUECKBM_TEXT)
        if record.kind == "marriage"
        or nb._glueckbm_child_name(record.name or "", record.father or "")
    ]
    ours = otherh.parse_glueckbm_records(GLUECKBM_TEXT)
    assert len(ours) == len(base)
    for ours_record, base_record in zip(ours, base):
        assert ours_record.row_index == base_record.row_index
        assert ours_record.kind == base_record.kind
        if base_record.kind == "marriage":
            assert [person.name for person in ours_record.persons] == [
                base_record.name,
                base_record.spouse,
            ]
        else:
            child = next(
                person for person in ours_record.persons if person.role == "child"
            )
            assert child.name == nb._glueckbm_child_name(
                base_record.name, base_record.father or ""
            )
            assert (child.birth_date, child.birth_place) == (
                base_record.birth_date,
                base_record.birth_place,
            )


def test_glueckbm_refuses_when_columns_straddle():
    document = otherh.parse_otherh_document(GLUECKBM_MERGED_TEXT, url=GLUECKBM_URL)
    assert document.layout is OtherHLayout.GLUECKBM
    assert document.refusal_reason == REFUSAL_GLUECKBM_COLUMNS
    assert document.records == ()


def test_glueckbm_refuses_a_standalone_section_rule():
    document = otherh.parse_otherh_document(
        GLUECKBM_SECTION_RULE_TEXT, url=GLUECKBM_URL
    )
    assert document.refusal_reason == REFUSAL_GLUECKBM_SECTIONS
    assert document.records == ()


def test_parse_glueckbm_records_refuses_a_non_glueckbm_document():
    """A parser handed the wrong layout refuses; it never re-dispatches."""
    with pytest.raises(otherh.OtherHRefusal) as excinfo:
        otherh.parse_glueckbm_records(KOBBESS_TEXT)
    assert excinfo.value.reason == REFUSAL_OTHERH_LAYOUT


def test_glueckbm_parse_is_deterministic():
    first = otherh.parse_glueckbm_records(GLUECKBM_TEXT)
    second = otherh.parse_glueckbm_records(GLUECKBM_TEXT)
    assert first == second


# ---------------------------------------------------------------------------
# kobbess: geometry, persons and edges
# ---------------------------------------------------------------------------


def test_kobbess_fixture_recovers_its_bands():
    """Assert the two-line fixture's own geometry (non-vacuity).

    The cuts are derived from the husband header but validated against every
    record line, including the indented wife lines and the ``?`` husband
    cells -- the two shapes ``registers._column_cuts``'s row predicate cannot
    see.
    """
    record_lines = [line for line in KOBBESS_BODY if line.strip()]
    cuts, labels = otherh._kobbess_cuts(KOBBESS_HUSBAND_HEADER, record_lines)
    assert labels == [
        "Husband Last, First",
        "Born",
        "Birthplace",
        "Film Film/It",
        "Village",
        "Remarks",
    ]
    assert cuts == [0, 34, 42, 78, 96, 114]


def test_kobbess_couple_record_states_two_persons_and_one_marriage():
    records = otherh.parse_kobbess_records(KOBBESS_TEXT)
    couple = records[0]
    assert couple.kind == "marriage"
    assert [person.role for person in couple.persons] == ["husband", "wife"]
    husband, wife = couple.persons
    assert (husband.name, husband.birth_date, husband.birth_place, husband.sex) == (
        "Rehberg, Karl",
        "1855",
        "Testdorf",
        "M",
    )
    assert (wife.name, wife.birth_date, wife.birth_place, wife.sex) == (
        "Mueller, Rosine",
        "1850",
        "Alt Arcis",
        "F",
    )
    assert len(couple.edges) == 1
    edge = couple.edges[0]
    assert (edge.kind, edge.role) == ("marriage", "spouse")
    # The index states no marriage date, so the event stays absent (honest).
    assert (edge.event_date, edge.event_place) == (None, None)


def test_kobbess_raw_line_is_the_two_line_block():
    """A two-line claim is evidenced by the block, not by either line alone."""
    records = otherh.parse_kobbess_records(KOBBESS_TEXT)
    couple = records[0]
    assert couple.raw_line.count("\n") == 1
    # The block is the record's own two source lines, with the fixed-width
    # padding trimmed from each line's end (the row model's convention).
    expected = "\n".join(line.rstrip() for line in KOBBESS_BODY[:2])
    assert couple.raw_line == expected
    rstripped_document = "\n".join(
        line.rstrip() for line in KOBBESS_TEXT.splitlines()
    )
    assert couple.raw_line in rstripped_document


def test_kobbess_placeholder_husband_keeps_the_wife_person():
    """kobbess1's ``?`` husband column: no marriage, but the wife survives."""
    records = otherh.parse_kobbess_records(KOBBESS_TEXT)
    wife_only = next(
        record
        for record in records
        if record.kind == "person"
        and any(person.name == "Adler, Maria" for person in record.persons)
    )
    assert len(wife_only.persons) == 1
    assert wife_only.persons[0].role == "wife"
    assert wife_only.persons[0].birth_date == "1872"
    assert wife_only.edges == ()


def test_kobbess_placeholder_wife_keeps_the_husband_person():
    records = otherh.parse_kobbess_records(KOBBESS_TEXT)
    husband_only = next(
        record
        for record in records
        if record.kind == "person"
        and any(person.name == "Adler, Karl" for person in record.persons)
    )
    assert len(husband_only.persons) == 1
    assert husband_only.persons[0].role == "husband"
    assert husband_only.persons[0].birth_date is None  # blank cell: no year
    assert husband_only.persons[0].birth_place == "Testdorf"
    assert husband_only.edges == ()


def test_kobbess_uncertain_year_is_kept_verbatim():
    records = otherh.parse_kobbess_records(KOBBESS_TEXT)
    husband = next(
        person
        for record in records
        for person in record.persons
        if person.name == "Kessler, Sterbweiderich"
    )
    assert husband.birth_date == "1888?"
    # The candidate vocabulary carries the year as an int, read but not
    # repaired; the verbatim cell stays in the evidence line.
    document = otherh.parse_otherh_document(KOBBESS_TEXT, url=KOBBESS_URL)
    result = otherh.project_otherh_document(document, "Sterbweiderich", "Kessler")
    assert result.person_facts[0].birth_year == "1888"


def test_kobbess_blank_birth_place_is_absent_not_a_placeholder():
    """A ``?`` birthplace is not a place (absence is honest, never "?")."""
    records = otherh.parse_kobbess_records(KOBBESS_TEXT)
    vogt = next(
        person
        for record in records
        for person in record.persons
        if person.name == "Vogt, Christian"
    )
    assert vogt.birth_date is None
    assert vogt.birth_place is None


def test_kobbess_too_short_table_refuses():
    document = otherh.parse_otherh_document(KOBBESS_TOO_SHORT_TEXT, url=KOBBESS_URL)
    assert document.layout is OtherHLayout.KOBBESS
    assert document.refusal_reason == REFUSAL_KOBBESS_COLUMNS
    assert document.records == ()


def test_kobbess_straddling_header_refuses():
    document = otherh.parse_otherh_document(KOBBESS_STRADDLING_TEXT, url=KOBBESS_URL)
    assert document.refusal_reason == REFUSAL_KOBBESS_COLUMNS
    assert document.records == ()


def test_kobbess_section_rule_refuses():
    document = otherh.parse_otherh_document(KOBBESS_SECTION_RULE_TEXT, url=KOBBESS_URL)
    assert document.refusal_reason == REFUSAL_KOBBESS_SECTIONS
    assert document.records == ()


def test_parse_kobbess_records_refuses_a_non_kobbess_document():
    with pytest.raises(otherh.OtherHRefusal) as excinfo:
        otherh.parse_kobbess_records(GLUECKBM_TEXT)
    assert excinfo.value.reason == REFUSAL_OTHERH_LAYOUT


def test_kobbess_parse_is_deterministic():
    assert otherh.parse_kobbess_records(KOBBESS_TEXT) == otherh.parse_kobbess_records(
        KOBBESS_TEXT
    )


# ---------------------------------------------------------------------------
# INV-03 gates: reject the edge, never the person
# ---------------------------------------------------------------------------


def test_self_parent_edge_is_rejected_and_both_persons_survive():
    """A row whose child repeats the father's name states no relationship."""
    records = otherh.parse_glueckbm_records(GLUECKBM_TEXT)
    self_parent = next(
        record
        for record in records
        if any(person.name == "Kessler, Georg" for person in record.persons)
    )
    # Both the father row and the child are Kessler, Georg: the identity is
    # one person, so the father edge is not a claim at all.
    assert [person.name for person in self_parent.persons] == [
        "Kessler, Georg",
        "Adler, Anna",
        "Kessler, Georg",
    ]
    assert [edge.role for edge in self_parent.edges] == ["mother"]
    assert self_parent.notes == ("otherh-parent-child-endpoints-are-one-identity",)


def test_self_marriage_edge_is_rejected_and_persons_survive():
    records = otherh.parse_kobbess_records(KOBBESS_TEXT)
    self_marriage = next(
        record
        for record in records
        if record.notes and "one-identity" in record.notes[0]
    )
    assert [person.name for person in self_marriage.persons] == [
        "Vogt, Christian",
        "Vogt, Christian",
    ]
    assert self_marriage.edges == ()
    assert self_marriage.notes == ("otherh-marriage-endpoints-are-one-identity",)


def test_parent_child_chronology_gate_rejects_and_keeps_persons():
    """The same chronological gate crawl.py uses, fired on the row's own years."""
    edge = OtherHEdge(
        kind="parent-child",
        role="father",
        anchor="Mustermann, Karl",
        relative="Mustermann, Anna",
        anchor_birth_date="1900",
        relative_birth_date="1905",  # child five years after the father
    )
    persons = (
        OtherHPerson(name="Mustermann, Karl", role="father", birth_date="1900"),
        OtherHPerson(name="Mustermann, Anna", role="child", birth_date="1905"),
    )
    edges, notes = otherh._apply_gates(persons, (edge,), 0)
    assert edges == ()
    assert len(notes) == 1
    assert notes[0].startswith("otherh-parent-child-chronology")
    assert [person.name for person in persons] == [
        "Mustermann, Karl",
        "Mustermann, Anna",
    ]


def test_marriage_gate_rejects_a_spouse_below_the_age_floor():
    edge = OtherHEdge(
        kind="marriage",
        role="spouse",
        anchor="Mustermann, Karl",
        relative="Mueller, Anna",
        anchor_birth_date="1920",
        relative_birth_date="1925",
        anchor_sex="M",
        relative_sex="F",
        event_date="1930",  # the groom would be ten
    )
    persons = (
        OtherHPerson(name="Mustermann, Karl", role="husband", birth_date="1920"),
        OtherHPerson(name="Mueller, Anna", role="wife", birth_date="1925"),
    )
    edges, notes = otherh._apply_gates(persons, (edge,), 0)
    assert edges == ()
    assert len(notes) == 1
    assert notes[0].startswith("otherh-marriage-chronology")
    assert "min plausible" in notes[0]


def test_marriage_gate_rejects_same_recorded_sex():
    """Two column-stated sexes that agree are positive evidence of a bad edge."""
    edge = OtherHEdge(
        kind="marriage",
        role="spouse",
        anchor="Mustermann, Karl",
        relative="Weber, Johann",
        anchor_sex="M",
        relative_sex="M",
    )
    persons = (
        OtherHPerson(name="Mustermann, Karl", role="husband", sex="M"),
        OtherHPerson(name="Weber, Johann", role="husband", sex="M"),
    )
    edges, notes = otherh._apply_gates(persons, (edge,), 0)
    assert edges == ()
    assert len(notes) == 1
    assert notes[0].startswith("otherh-marriage-sex")


def test_gates_keep_an_edge_that_states_too_little_to_reject():
    """Absence of evidence is not evidence of a bad edge (sanity's contract)."""
    edge = OtherHEdge(
        kind="parent-child",
        role="father",
        anchor="Mustermann, Karl",
        relative="Mustermann, Elisabeth",
    )
    persons = (
        OtherHPerson(name="Mustermann, Karl", role="father"),
        OtherHPerson(name="Mustermann, Elisabeth", role="child"),
    )
    edges, notes = otherh._apply_gates(persons, (edge,), 0)
    assert edges == (edge,)
    assert notes == ()


# ---------------------------------------------------------------------------
# Projection: persons into facts, edges into review candidates
# ---------------------------------------------------------------------------


def test_kobbess_subject_gets_a_person_fact_and_a_marriage_candidate():
    document = otherh.parse_otherh_document(KOBBESS_TEXT, url=KOBBESS_URL)
    result = otherh.project_otherh_document(document, "Johann", "Mustermann")
    assert len(result.person_facts) == 1
    fact = result.person_facts[0]
    assert (fact.raw_name, fact.birth_year, fact.birth_place, fact.sex) == (
        "Mustermann, Johann",
        "1886",
        "Testdorf",
        "M",
    )
    assert fact.is_subject is True
    assert fact.document_url == KOBBESS_URL
    # The row is the evidence for every field it states.
    assert set(fact.evidence) == {"birth_year", "birth_place", "sex"}
    # Two records print this couple; the review queue gets one claim.
    assert len(result.candidates) == 1
    candidate = result.candidates[0]
    assert candidate.format == OTHERH_FORMAT
    assert (candidate.kind, candidate.role) == ("marriage", "spouse")
    assert candidate.subject_name == "Mustermann, Johann"
    assert candidate.relative_name == "Weber, Magdalena"
    assert (candidate.subject_birth_year, candidate.relative_birth_year) == (1886, 1886)
    assert candidate.document_url == KOBBESS_URL


def test_kobbess_wife_viewpoint_mirrors_the_husband_viewpoint():
    document = otherh.parse_otherh_document(KOBBESS_TEXT, url=KOBBESS_URL)
    husband_view = otherh.project_otherh_document(document, "Johann", "Mustermann")
    wife_view = otherh.project_otherh_document(document, "Magdalena", "Weber")
    assert wife_view.person_facts[0].sex == "F"
    assert wife_view.person_facts[0].birth_year == "1886"
    assert len(wife_view.candidates) == 1
    # One stated couple, one content-derived identity (D201): the endpoint
    # sorting makes the two viewpoints collapse to one reviewable claim.
    assert candidate_stable_id(
        husband_view.candidates[0]
    ) == candidate_stable_id(wife_view.candidates[0])


def test_kobbess_duplicate_records_yield_one_candidate():
    """The index prints some couples twice; the review queue must not."""
    document = otherh.parse_otherh_document(KOBBESS_TEXT, url=KOBBESS_URL)
    records = [
        record
        for record in document.records
        if any(person.name == "Mustermann, Johann" for person in record.persons)
    ]
    assert len(records) == 2  # both printed rows are kept as records
    result = otherh.project_otherh_document(document, "Johann", "Mustermann")
    assert len(result.candidates) == 1


def test_kobbess_record_naming_somebody_else_emits_nothing():
    """INV-01: another person's record is that person's claim, not the subject's."""
    document = otherh.parse_otherh_document(KOBBESS_TEXT, url=KOBBESS_URL)
    result = otherh.project_otherh_document(document, "August", "Woltdammmann")
    assert result.person_facts == ()
    assert result.candidates == ()


def test_glueckbm_yields_parent_child_candidates_and_no_person_facts():
    """The M055 shape: a relationship row contributes candidates, no facts."""
    document = otherh.parse_otherh_document(GLUECKBM_TEXT, url=GLUECKBM_URL)
    result = otherh.project_otherh_document(document, "Karl", "Mustermann")
    assert result.person_facts == ()
    parent_child = [c for c in result.candidates if c.kind == "parent-child"]
    assert len(parent_child) == 1
    claim = parent_child[0]
    assert claim.role == "father"
    assert claim.subject_name == "Mustermann, Karl"
    assert claim.relative_name == "Mustermann, Elisabeth"
    assert claim.relative_birth_year == 1900
    assert claim.relative_birth_place == "Testdorf"
    marriage = [c for c in result.candidates if c.kind == "marriage"]
    assert len(marriage) == 1
    assert (marriage[0].marriage_year, marriage[0].marriage_place) == (
        1925,
        "Testdorf",
    )


def test_glueckbm_parent_child_claim_has_one_identity_across_viewpoints():
    """A parent's read and the child's read rebuild the same claim (D201)."""
    document = otherh.parse_otherh_document(GLUECKBM_TEXT, url=GLUECKBM_URL)
    parent_view = otherh.project_otherh_document(document, "Karl", "Mustermann")
    child_view = otherh.project_otherh_document(document, "Elisabeth", "Mustermann")
    father_claim = next(
        candidate
        for candidate in parent_view.candidates
        if candidate.role == "father"
    )
    child_claims = {
        candidate_stable_id(candidate): candidate
        for candidate in child_view.candidates
        if candidate.kind == "parent-child"
    }
    assert candidate_stable_id(father_claim) in child_claims
    rebuilt = child_claims[candidate_stable_id(father_claim)]
    assert (rebuilt.subject_name, rebuilt.relative_name) == (
        "Mustermann, Karl",
        "Mustermann, Elisabeth",
    )


def test_glueckbm_self_parent_claim_is_not_queued():
    document = otherh.parse_otherh_document(GLUECKBM_TEXT, url=GLUECKBM_URL)
    result = otherh.project_otherh_document(document, "Georg", "Kessler")
    assert all(
        candidate.kind != "parent-child"
        or candidate.subject_name != candidate.relative_name
        for candidate in result.candidates
    )


def test_refused_document_projects_nothing():
    document = otherh.parse_otherh_document(KOBBESS_TOO_SHORT_TEXT, url=KOBBESS_URL)
    result = otherh.project_otherh_document(document, "Karl", "Rehberg")
    assert result.person_facts == ()
    assert result.candidates == ()
    assert result.refusal_reason == REFUSAL_KOBBESS_COLUMNS
    assert result.record_count == 0


# ---------------------------------------------------------------------------
# Registry adapter and small helpers
# ---------------------------------------------------------------------------


def test_records_as_parsed_maps_every_record_kind():
    document = otherh.parse_otherh_document(KOBBESS_TEXT, url=KOBBESS_URL)
    parsed = otherh.records_as_parsed(document)
    assert all(isinstance(record, nb.ParsedRecord) for record in parsed)
    marriage = next(record for record in parsed if record.kind == "marriage")
    assert (marriage.role, marriage.name, marriage.spouse) == (
        "spouse",
        "Rehberg, Karl",
        "Mueller, Rosine",
    )
    person = next(
        record
        for record in parsed
        if record.kind == "person" and record.name == "Adler, Maria"
    )
    assert (person.role, person.sex, person.birth_date, person.birth_place) == (
        "person",
        "F",
        "1872",
        "Testdorf",
    )

    glueckbm = otherh.records_as_parsed(
        otherh.parse_otherh_document(GLUECKBM_TEXT, url=GLUECKBM_URL)
    )
    birth = next(record for record in glueckbm if record.kind == "birth")
    assert birth.name == "Mustermann, Elisabeth"
    assert (birth.father, birth.mother) == ("Mustermann, Karl", "Mueller, Anna")
    assert (birth.birth_date, birth.birth_place) == ("1 Jan 1900", "Testdorf")
    marriage_row = next(
        record for record in glueckbm if record.kind == "marriage"
    )
    assert (marriage_row.event_date, marriage_row.event_place) == (
        "5 May 1925",
        "Testdorf",
    )


def test_record_person_names_lists_the_rows_identities():
    document = otherh.parse_otherh_document(GLUECKBM_TEXT, url=GLUECKBM_URL)
    names = otherh.record_person_names(document.records[0])
    assert names == (
        "Mustermann, Karl",
        "Mueller, Anna",
        "Mustermann, Elisabeth",
    )


def test_broken_parser_is_a_named_refusal(monkeypatch):
    """A parser bug is ``parser-error``; a half-emitted record set is untrusted."""

    def boom(text):
        raise ValueError("synthetic parser bug")

    monkeypatch.setattr(otherh, "parse_kobbess_records", boom)
    document = otherh.parse_otherh_document(KOBBESS_TEXT, url=KOBBESS_URL)
    assert document.layout is OtherHLayout.KOBBESS
    assert document.refusal_reason == "parser-error"
    assert document.records == ()


def test_document_counters_count_mentions_not_distinct_people():
    document = otherh.parse_otherh_document(KOBBESS_TEXT, url=KOBBESS_URL)
    assert document.named_person_count == sum(
        len(record.persons) for record in document.records
    )
    assert document.edge_count == sum(
        len(record.edges) for record in document.records
    )


def test_debug_logging_never_carries_a_name(caplog):
    """The parsers' observability is counts and codes only (INV-05)."""
    caplog.set_level(logging.DEBUG, logger="odessa")
    otherh.parse_otherh_document(GLUECKBM_TEXT, url=GLUECKBM_URL)
    otherh.parse_otherh_document(KOBBESS_TEXT, url=KOBBESS_URL)
    otherh.parse_otherh_document(KOBBESS_TOO_SHORT_TEXT, url=KOBBESS_URL)
    for name in (
        "Mustermann",
        "Mueller",
        "Weber",
        "Rehberg",
        "Adler",
        "Kessler",
        "Vogt",
        "Testdorf",
    ):
        assert name not in caplog.text


def test_candidate_vocabulary_rejects_an_unknown_kind():
    """The review vocabulary is closed; a new kind must be added consciously."""
    with pytest.raises(ValueError):
        CandidateFact(
            format=OTHERH_FORMAT,
            kind="engagement",
            role="spouse",
            subject_name="Mustermann, Karl",
            relative_name="Mueller, Anna",
            document_url=KOBBESS_URL,
            row_index=0,
            evidence_snippet="",
        )
