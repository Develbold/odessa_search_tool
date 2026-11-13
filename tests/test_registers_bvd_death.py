"""Bessarabian Village Death Records 187x register shape (M050/S02 T03).

Two guards used to refuse the whole 187x death document, and with it the
missing 1876 death evidence:

* ``_derive_record_kind`` returned kind-disagrees because the header carries
  a ``Birth Place`` column. In a death register that column names the
  deceased's origin -- a when-column for this record kind, not a
  contradictory event word.
* ``_column_cuts`` refused because the combined ``Year Place`` header token's
  single-space word gap does not line up with the fixed-width data gutter, so
  the label straddles the Year|Place cut at column 49.

The fixture below reproduces the column geometry only; every row is
synthetic (SYNTHETIC_POOL names, INV-05), never a real family row. The
header is built by padding from the column starts so the geometry reads
explicitly:

  col  0..36  Last, First   (37-wide)
  col 37..43  Date          ( 7-wide, right-aligned)
  col 44..48  Year          ( 5-wide, left-aligned)
  col 49..60  Place         (12-wide)
  col 61..74  Birth Place   (14-wide)
  col 75..83  Father        ( 9-wide)
  col 84..109 Mother        (26-wide)
  col 110..119 Film/It      (10-wide)
  col 120+    Pge

The header writes ``Year Place`` as ONE token (single space) starting at
col 44, while the data gutter sits at col 49: header[44:49] is ``Year `` and
header[49:54] is ``Place``. No single row leaves a gutter at col 44, so the
token's nearest safe cut is 49 -- the straddle. The mixed date widths
("3 Sep" beside "23 Sept") also keep the day/month space from forming a
false gutter inside the Date band.
"""

from __future__ import annotations

from odessa_tool import registers
from odessa_tool.registers import (
    REFUSAL_KIND_DISAGREES,
    REFUSAL_STRADDLES_CUT,
    _column_cuts,
    _derive_record_kind,
    _find_header,
    _parse_rows,
    _refusal_reason,
    _split_straddling_label,
)

from .fixtures.register_refusal_classes import STRADDLES_DOC

_TITLE = "Neu Arcis Death Records, 1870-1885 (synthetic)"

_BVD_DEATH_HEADER = (
    "Last, First".ljust(37)
    + "Date".ljust(7)
    + "Year Place".ljust(17)
    + "Birth Place".ljust(14)
    + "Father".ljust(9)
    + "Mother".ljust(26)
    + "Film/It".ljust(10)
    + "Pge"
)


def _bvd_row(name, date, year, place, birth_place, father, mother, film, pge):
    """One fixed-width row in the 187x death-register geometry above."""
    return (
        name.ljust(37)
        + date.rjust(7)
        + year.ljust(5)
        + place.ljust(12)
        + birth_place.ljust(14)
        + father.ljust(9)
        + mother.ljust(26)
        + film.ljust(10)
        + pge
    )


# Six rows, so the parse clears _MIN_DATA_ROWS. "Steinmark, Katharina" is the
# pin: a death entry at Neu Arcis whose father cell states the given name
# only, exactly like the real register's patrilineal Father column.
_BVD_DEATH_ROWS = [
    _bvd_row("Steinmark, Katharina", "3 Sep", "1876", "Neu Arcis", "Neu Arcis",
             "Ludwig", "Mueller, Christina", "1766533/1", "14"),
    _bvd_row("Steinmark, Johann", "12 Aug", "1874", "Neu Arcis", "Neu Arcis",
             "Ludwig", "Mueller, Christina", "1766533/1", "15"),
    _bvd_row("Dornfeld, Jakob", "7 Oct", "1878", "Arzis", "Arzis",
             "Adam", "Quellmoor, Eva", "1766532/1", "109"),
    _bvd_row("Quellenfeld, Eva", "15 Jan", "1880", "Sterbweideenstal", "Sterbweideenstal",
             "Peter", "Dornbrunn, Maria", "2766533/1", "14"),
    _bvd_row("Ahornbeck, Otto", "28 Dec", "1881", "Neu Arcis", "Neu Arcis",
             "Sterbweiderich", "Quellenfeld, Christiana", "2766533/1", "16"),
    _bvd_row("Woltdammmann, Ida", "23 Sept", "1882", "Arzis", "Arzis",
             "Wilhelm", "Silberaue, Katharina", "2766532/1", "9"),
]

_BVD_DEATH_DOC = "\n".join([_TITLE, "", _BVD_DEATH_HEADER, *_BVD_DEATH_ROWS]) + "\n"


def _data_lines():
    return _BVD_DEATH_DOC.splitlines()[3:]


# ----------------------------------------------------------------------
# (a) the two guards now accept the shape
# ----------------------------------------------------------------------

def test_the_straddling_year_place_label_is_split_at_the_data_gutter():
    established = _column_cuts(_BVD_DEATH_HEADER, _data_lines())
    assert established is not None
    cuts, labels = established

    # The label split at the Year|Place data gutter, with the label's own
    # start inserted as the Year band cut (44) so each half owns its data.
    assert labels == [
        "Last, First", "Date", "Year", "Place",
        "Birth Place", "Father", "Mother", "Film/It", "Pge",
    ]
    assert cuts == [0, 37, 44, 49, 61, 75, 84, 110, 120]
    assert labels.index("Year") + 1 == labels.index("Place")


def test_the_birth_place_column_does_not_make_a_death_register_disagree():
    index, header = _find_header(_BVD_DEATH_DOC)
    assert (index, header) == (2, _BVD_DEATH_HEADER)
    # The leading line states deaths; the header's Birth Place column names
    # the deceased's origin, so it is not an event-kind contradiction.
    assert _derive_record_kind(_BVD_DEATH_DOC, index, header) == ("death", None)


def test_the_document_parses_instead_of_being_refused():
    assert len(_parse_rows(_BVD_DEATH_DOC)) == len(_BVD_DEATH_ROWS)
    assert _refusal_reason(_BVD_DEATH_DOC) is None


# ----------------------------------------------------------------------
# (b) the parsed rows carry the right roles and the right event class
# ----------------------------------------------------------------------

def _row_by_name(surname, given):
    return next(
        r for r in _parse_rows(_BVD_DEATH_DOC)
        if (r.surname, r.given) == (surname, given)
    )


def test_a_death_row_yields_death_date_place_and_the_inferred_father_surname():
    katharina = _row_by_name("Steinmark", "Katharina")

    assert (katharina.death_year, katharina.death_place) == ("3 Sep 1876", "Neu Arcis")
    # A death-kind row states no birth data at all (T03's row routing): the
    # register's when-blob is the death event, not a birth.
    assert (katharina.birth_year, katharina.birth_place) == (None, None)

    assert katharina.father == "Ludwig"
    assert katharina.father_name() == "Ludwig Steinmark"


def test_a_row_with_a_mother_and_film_page_columns_keeps_its_roles():
    katharina = _row_by_name("Steinmark", "Katharina")

    # The Mother column keeps its surname-then-given-name role and the
    # trailing Film/It + Pge columns stay provenance -- neither is folded
    # into the mother's name or the death place.
    assert katharina.mother_name() == "Christina Mueller"
    assert katharina.death_place == "Neu Arcis"
    assert "1766533/1" in katharina.raw
    assert katharina.raw.rstrip().endswith("14")


# ----------------------------------------------------------------------
# (c) negative surface: the guards still refuse when they should
# ----------------------------------------------------------------------

def test_a_straddling_label_with_an_unrecognized_half_still_refuses():
    # The tracked label-straddles-cut fixture is "Father Given" across the
    # Mother cut: splitting would leave an unrecognized "Give"/"iven" half,
    # so the split is not accepted and the document stays refused.
    assert _column_cuts(
        STRADDLES_DOC.splitlines()[2], STRADDLES_DOC.splitlines()[3:]
    ) is None
    assert _parse_rows(STRADDLES_DOC) == []
    assert _refusal_reason(STRADDLES_DOC) == REFUSAL_STRADDLES_CUT


def test_the_split_helper_accepts_only_two_known_halves():
    header = "x" * 44 + "Year Place"
    assert _split_straddling_label(header, 44, "Year Place", {49}) == (
        49, "Year", "Place",
    )

    header = "x" * 40 + "Father Given"
    # Both an unrecognized right half ("Give"/"iven"/"Given") and no safe
    # boundary are refusals, never a guess.
    assert _split_straddling_label(header, 40, "Father Given", {48}) is None
    assert _split_straddling_label(header, 40, "Father Given", set()) is None


def test_a_birth_date_column_on_a_death_register_still_disagrees():
    # The exemption is only for a birth/born PLACE column on a death
    # register. An event-word column of the opposite class is still a
    # self-contradicting header.
    doc = "\n".join([
        "Neu Arcis Death Records (synthetic)",
        "",
        "Last, First     D/M   Year   Birth Date       Father          Mother",
        "Steinmark, Otto        1853   Arzis             Sterbweiderich       Mueller, Christina",
        "Steinmark, Ida         1854   Arzis             Sterbweiderich       Mueller, Christina",
    ]) + "\n"
    index, header = _find_header(doc)
    assert _derive_record_kind(doc, index, header) == (None, REFUSAL_KIND_DISAGREES)


def test_a_birth_place_column_on_a_birth_register_is_unchanged():
    # The kind exemption is death-only; on a birth register a Birth Place
    # column names the event itself and was never a disagreement.
    doc = "\n".join([
        "Neu Arcis Birth Records, 1870-1885 (synthetic)",
        "",
        "Last, First                    D/M   Year Birth Place       Father          Mother",
        "Steinmark, Otto                3 Sep 1876 Neu Arcis         Sterbweiderich       Mueller, Christina",
        "Steinmark, Ida                12 Aug 1874 Neu Arcis         Sterbweiderich       Mueller, Christina",
    ]) + "\n"
    index, header = _find_header(doc)
    assert _derive_record_kind(doc, index, header) == ("birth", None)


# ----------------------------------------------------------------------
# (d) REG-FM control: the reviewed shape's roles are byte-for-byte unchanged
# ----------------------------------------------------------------------

_REG_FM_DOC = """Neu Arcis Birth Records, 1900-1920 (synthetic)

Last, First                   Date   Year Place         Father          Mother                   Film/It   Pge
Steinmark, Magdalene          18 Jan 1908 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Steinmark, Pauline            25 Oct 1909 Neu Arcis     Sterbweiderich       Quellenfeld, Christiana  2766533/1 14
Dornfeld, Jakob               28 Dec 1861 Neu Arcis     Johann Georg    Quellmoor, Eva           2766532/1 109
Achterberg, Jakob              7 May 1835 Neu Arcis     Jakob           Ehrenfels, Justine       2766532/1 8
Quellenfeld, Christiana       23 Jun 1881 Neu Arcis     Peter                                    2766533/1 14
"""


def test_the_plain_reg_fm_shape_keeps_its_birth_roles():
    rows = _parse_rows(_REG_FM_DOC)
    magdalene = next(r for r in rows if r.given == "Magdalene")
    assert (magdalene.birth_year, magdalene.birth_place) == ("18 Jan 1908", "Neu Arcis")
    assert (magdalene.death_year, magdalene.death_place) == (None, None)
    assert magdalene.father_name() == "Sterbweiderich Steinmark"
    assert magdalene.mother_name() == "Christiana Quellenfeld"


def test_the_plain_reg_fm_header_still_maps_its_own_columns():
    index, header = _find_header(_REG_FM_DOC)
    established = _column_cuts(header, _REG_FM_DOC.splitlines()[index + 1:])
    assert established is not None
    _, labels = established
    # "Year Place" stays ONE when-label here: the data gutter closest to its
    # start does not fall between the two words, so no split is invented.
    assert "Year Place" in labels
    assert "Year" not in labels and "Place" not in labels
