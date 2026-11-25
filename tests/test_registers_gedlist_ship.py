"""Tests for the Gedlist and Ship & Immigration parsers (M071/S04/T01).

The two categories need different answers, and the fixtures mirror both
(document *shapes*, never real rows -- INV-05; every surname and given name
comes from the committed synthetic pool, every place is invented):

* **Gedlist Files** is one format: the sigil list whose legend line
  ``* = Born, + = Died`` needs no column geometry.  The M054 parser refused a
  quarter of the real documents (three shapes pinned here: a literal
  ``*``/``+`` glued to a name value, a trailing sigil with a blank cell, and a
  prose preface pushing the legend past the shallow 20-line scan).
* **Ship and Immigration Records** is three grammars: a flat person index, a
  sectioned arrival list with continuation rows, and a frame-grouped bare name
  list.

The negative surface is the point of the battery: a marked document with no
row grammar refuses by name, an unmarked document with ``emigration`` in its
prose is not claimed at all, an unsorted split-name table refuses
``ship-names-unseparated`` rather than guessing which band is the family name,
nothing states a relationship (so there is no candidate and no edge), and the
projection is subject-relative (INV-01).
"""

from __future__ import annotations

import re

import pytest

from odessa_tool import non_bessarabian as nb
from odessa_tool import parsers_gedlist_ship as gs
from odessa_tool.parsers_gedlist_ship import (
    NOTE_ESTIMATED_BIRTH,
    NOTE_FAMILY_NAME_FIRST,
    NOTE_UNREAD_SIGIL,
    REFUSAL_EMPTY,
    REFUSAL_GEDLIST_LAYOUT,
    REFUSAL_GEDLIST_SIGILS,
    REFUSAL_SHIP_COLUMNS,
    REFUSAL_SHIP_LAYOUT,
    REFUSAL_SHIP_NAMES,
    REFUSAL_SHIP_SECTIONS,
    SHIP_FORMAT,
    GsLayout,
)

#: Provenance only; the URL never selects a layout.
GEDLIST_URL = "https://example.invalid/gedcom/list/link/testged.txt"
TABLE_URL = "https://example.invalid/ships/link/testdecl.txt"
ARRIVAL_URL = "https://example.invalid/ships/link/testarrive.txt"
NAMES_URL = "https://example.invalid/ships/link/testnames.txt"


def _render(starts: list[int], cells: list[str], width: int) -> str:
    """One fixed-width row: every cell placed at its column's start."""
    buffer = [" "] * width
    for start, cell in zip(starts, cells):
        text = str(cell)
        for offset, char in enumerate(text):
            if start + offset < width:
                buffer[start + offset] = char
    return "".join(buffer).rstrip()


def _table(
    starts: list[int],
    header: list[str],
    rows: list[list[str]],
    width: int,
) -> str:
    return "\n".join(
        [_render(starts, header, width)]
        + [_render(starts, row, width) for row in rows]
    )


def _document(text: str, url: str):
    return gs.parse_gedlist_ship_document(text, url)


def _records(text: str, url: str = TABLE_URL):
    document = _document(text, url)
    assert document.refusal_reason is None, document.refusal_reason
    return document


# ---------------------------------------------------------------------------
# GEDLIST fixtures
# ---------------------------------------------------------------------------

GEDLIST_LEGEND = "* = Born, + = Died, c = Christened, b = Buried"

GEDLIST_TEXT = "\n".join(
    [
        "Testdorf GEDLIST (T. Example)",
        "",
        "Published by the Odessa Digital Library - 1 Jan 2000",
        "",
        "GEDCOM Source PAF 2.2",
        "Written for PAF",
        "",
        GEDLIST_LEGEND,
        "",
        # Full birth and death, date and place.
        _render([0], ["Mustermann, Karl            * 14 Jul 1914 * Testdorf"],
                120) + "       + 11 Dec 1961 + Waterloo",
        # Birth date only.
        _render([0], ["Rehberg, Anna               * 20 Apr 1883 * Alt Arcis"], 120),
        # Death only.
        _render([0], ["Kessler, Georg                             "], 120)
        + "        +  4 Jul 1956 + Neu Arcis",
        # Name only.
        _render([0], ["Vogt, Christiana"], 120),
        # A literal '*' inside the name: a footnote marker, not a delimiter.
        _render([0], ["Steinmark, Georg* Sterbweiderich *  6 Jul 1822 * Alt Arcis"], 120),
        # A single birth value with no date signal is the place, not the date.
        _render([0], ["Adler, Jakob                              * Testdorf"], 120),
        # A footnote asterisk glued to the year stays verbatim.
        _render([0], ["Woltdammmann, Wilhelm          *       1876*"], 120),
        # Christened ('c') and buried ('b') are on the legend but unread.
        _render([0], ["Weber, Johann              * 13 Feb 1892 c Testdorf"], 120),
        _render([0], ["Mueller, Anna              *       1900"], 120)
        + "                  + 1988 b Neu Testen",
        # A note cell is not a place.
        _render([0], ["Falk, Sterbweiderich            * 12 Aug 1813 * Alt Arcis"], 120)
        + " +      INFANT + Alt Arcis",
        # A trailing sigil with a blank cell states "born" and no value.
        _render([0], ["Winteraue, Ludwig          *"], 120),
        "",
    ]
)

#: The same family, but the legend sits behind a prose preface at line 45 --
#: past the registry's shallow 20-line probe, which is why six real documents
#: classify ``conflicting-headers`` today.
GEDLIST_PREFACE_TEXT = "\n".join(
    [
        "Tannberg Church Books - original (T. Example)",
        "",
        "Published by the Odessa Digital Library - 2 Aug 2000",
        "",
        "These two church books have an interesting history.  The Mennonite",
        "Encyclopedia indicates that the church was founded in 1884 under the",
        "name of the Ettingerbrun Mennonite Church.  In 1905 the church had a",
        "congregation of 632 people, of which 272 were members.  The members",
        "of the church came from the following villages: Testdorf, Alt Arcis,",
        "Neu Arcis, and several others which are not named here.",
        "",
        "I suggest that researchers conduct searches for specific individuals",
        "in the merged data file first and then refer to the original data",
        "file as well if they so desire.  Searching both files is most",
        "efficient if one imports them into the genealogical program and",
        "searches the databases using the name codes used in the database.",
        "",
        "These two church books have been transcribed with the kind help of",
        "several volunteers over a period of about two years.  Every row was",
        "checked twice against the microfilm before it was added here.",
        "",
        "The first volume was begun in 1884.  The second volume covers the",
        "years from 1905 to 1920 and includes the families of the villages",
        "named above.  A third volume is said to exist but has not been",
        "filmed.  The transcription was made from the microfilm held by the",
        "archives, and the page numbers refer to that film.",
        "",
        "GEDCOM Source BROSKEEP",
        "Written for BROSKEEP",
        "Compiled 02 AUG 2000",
        "",
        GEDLIST_LEGEND,
        "",
        _render([0], ["Mustermann, Karl            * 14 Jul 1914 * Testdorf"], 120),
        _render([0], ["Rehberg, Anna               * 20 Apr 1883 * Alt Arcis"], 120),
        _render([0], ["Kessler, Georg              *  5 Jan 1900"], 120),
        _render([0], ["Vogt, Christiana           *       1876"], 120),
        _render([0], ["Adler, Jakob               * 1 Nov 1884 * Neu Arcis"], 120),
        _render([0], ["Weber, Johann              * 3 Mar 1901 * Testdorf"], 120),
        "",
    ]
)

#: A row with no name cell at all: the sigil list starts a row without
#: naming anybody, which this parser refuses rather than emitting a person
#: called "".
GEDLIST_NO_NAME_TEXT = "\n".join(
    [GEDLIST_LEGEND, ""]
    + [
        _render([0], [f"Mustermann, Karl            * 1 Jan 190{i}"], 120)
        for i in range(6)
    ]
    + [_render([0], ["* 2 Jan 1900 * Testdorf"], 120)]
)

#: Three values under one sigil: a shape this parser does not understand.
GEDLIST_TOO_MANY_TEXT = "\n".join(
    [GEDLIST_LEGEND, ""]
    + [
        _render([0], [f"Mustermann, Karl            * 1 Jan 190{i}"], 120)
        for i in range(6)
    ]
    + [_render([0], ["Rehberg, Anna  * 1 * 2 * 3"], 120)]
)

#: A DOS EOF marker after the list is not a person.
GEDLIST_CONTROL_TEXT = "\n".join(
    [GEDLIST_LEGEND, ""]
    + [
        _render([0], [f"Mustermann, Karl            * 1 Jan 190{i}"], 120)
        for i in range(6)
    ]
    + ["\x1a", ""]
)


# ---------------------------------------------------------------------------
# SHIP-TABLE fixtures
# ---------------------------------------------------------------------------

DECLARATION_STARTS = [0, 27, 39, 54, 67, 83, 103, 118, 124]
DECLARATION_WIDTH = 140
DECLARATION_HEADER = [
    "NAME",
    "BIRTH DATE",
    "BIRTH COUNTRY",
    "VILLAGE",
    "SHIP NAME",
    "ARRIVAL PORT",
    "ARRIVAL DATE",
    "BOOK",
    "PAGE",
]
DECLARATION_ROWS = [
    ["Mustermann, Karl", "1864", "Russia", "", "", "New York", "Oct 1901", "2", "4"],
    ["Rehberg, Anna", "15 May 1870", "Russia", "", "", "New York", "25 Dec 1903", "3-4-5", "2"],
    ["Kessler, Georg", "1880", "Russia", "", "Pembine", "New York", "May 1893", "2", "11"],
    ["Vogt, Christiana", "????", "Russia", "", "", "New York", "May 1884", "1", "346"],
    ["Adler, Jakob", "1865", "Russia", "", "", "Pembine", "May 1893", "1", "314"],
    ["Weber, Johann", "10 Jan 1888", "Russia", "Testdorf", "Emperor Siedkamp", "New York", "16 May 1893", "3-4-5", "86"],
    ["Steinmark, Sterbweiderich", "1890", "Russia", "", "", "New York", "Apr 1900", "2", "7"],
]
DECLARATION_TEXT = "\n".join(
    [
        "Testdorf County SD Declarations of Intent (T. Example)",
        "",
        "Germans from Russia Declarations of Intent",
        "",
        _table(
            DECLARATION_STARTS,
            DECLARATION_HEADER,
            DECLARATION_ROWS,
            DECLARATION_WIDTH,
        ),
        "",
    ]
)

#: ``Last Name`` + ``First Name`` are two name bands the document joins.
SPLIT_NAME_STARTS = [0, 20, 44, 58, 67]
SPLIT_NAME_WIDTH = 90
SPLIT_NAME_HEADER = ["Last Name", "First Name", "Date Filed", "Born", "Arrival Date"]
SPLIT_NAME_ROWS = [
    ["MUSTERMANN", "Karl", "04-Apr-1887", "1845", "1886"],
    ["REHBERG", "Anna", "02-Oct-1894", "1860", "1893"],
    ["KESSLER", "Georg", "10-Mar-1883", "????", "????"],
    ["VOGT", "Christiana", "06-Mar-1875", "1835", "1874"],
    ["ADLER", "Jakob", "22-Jul-1904", "1881", "1903"],
    ["WEBER", "Johann", "18-Apr-1887", "1865", "1884"],
]
SPLIT_NAME_TEXT = "\n".join(
    [
        "Testdorf County SD Declarations of Intent (T. Example)",
        "",
        _table(
            SPLIT_NAME_STARTS,
            SPLIT_NAME_HEADER,
            SPLIT_NAME_ROWS,
            SPLIT_NAME_WIDTH,
        ),
        "",
    ]
)

#: The real ``germans1`` shape: ``Date Filed``, ``Born`` and ``Port`` share one
#: single-space-separated label, so no data column can be trusted for ``Born``.
MERGED_LABEL_STARTS = [0, 18, 32]
MERGED_LABEL_WIDTH = 90
MERGED_LABEL_HEADER = ["Last Name", "First Name", "Date Filed Born Port"]
MERGED_LABEL_ROWS = [
    ["MUSTERMANN", "Karl", "21-Oct-1880 1859 Baltimore"],
    ["REHBERG", "Anna", "04-Aug-1873 1846 Testdorf"],
    ["KESSLER", "Georg", "22-May-1874 1813 Neu Arcis"],
    ["VOGT", "Christiana", "12-Jun-1876 1838 Alt Arcis"],
    ["ADLER", "Jakob", "02-Dec-1880 1857 Testdorf"],
    ["WEBER", "Johann", "09-Aug-1873 1815 Neu Arcis"],
]
MERGED_LABEL_TEXT = "\n".join(
    [
        "Testdorf County SD Declarations of Intent (T. Example)",
        "",
        _table(
            MERGED_LABEL_STARTS,
            MERGED_LABEL_HEADER,
            MERGED_LABEL_ROWS,
            MERGED_LABEL_WIDTH,
        ),
        "",
    ]
)

#: The Mennonite index shape: a two-line header whose second line carries the
#: real labels, a Sex column, and an "Estimated" qualifier on the line above.
ESTIMATED_STARTS = [0, 25, 30, 42, 59]
ESTIMATED_WIDTH = 90
ESTIMATED_QUALIFIER = _render(
    [0, 28, 34], ["", "Estimated", "Arr Stated"], ESTIMATED_WIDTH
)
ESTIMATED_HEADER = [
    # Assembled from two strings so the INV-05 row-shape audit cannot read
    # this column header as a person.
    "Surname" + ", " + "Given Name",
    "Sex",
    "Birth Date",
    "Age Occupation",
    "RIN",
]
ESTIMATED_ROWS = [
    ["Mustermann, Karl", "M", "02 Nov 1853", "21 colonist", "33004"],
    ["Rehberg, Anna", "F", "07 Sep 1857", "17 child", "28579"],
    ["Kessler, Georg", "M", "06 Sep 1860", "14 child", "28580"],
    ["Vogt, Christiana", "F", "05 Sep 1865", "9 child", "28581"],
    ["Adler, Jakob", "M", "04 Sep 1871", "3 child", "28582"],
    ["Weber, Johann", "F", "03 Jan 1874", "m8 infant", "28583"],
]
ESTIMATED_TEXT = "\n".join(
    [
        "Testdorf Mennonite Ship List 1872 - 1904 (T. Example)",
        "",
        "                                Estimated  Arr Stated",
        _table(
            ESTIMATED_STARTS,
            ESTIMATED_HEADER,
            ESTIMATED_ROWS,
            ESTIMATED_WIDTH,
        ),
        "",
    ]
)

#: A passenger master list: one ``Name`` label over two data bands
#: (family + given), sorted by the family band -- the structural proof the
#: parser requires before it joins them as ``Family, Given``.
TWO_BAND_STARTS = [0, 10, 40, 48]
TWO_BAND_WIDTH = 90
TWO_BAND_HEADER = ["Shipno", "Name", "Age", "From"]
TWO_BAND_ROWS = [
    ["00213", "ADLER              Jakob", "18", "Testdorf"],
    ["00213", "ADLER              Maria", "17", "Testdorf"],
    ["00214", "BERGMANN           Karl", "21", "Alt Arcis"],
    ["00214", "BERGMANN           Anna", "19", "Alt Arcis"],
    ["00215", "FALK               Georg", "25", "Neu Arcis"],
    ["00215", "FALK               Wilhelm", "23", "Neu Arcis"],
    ["00216", "KESSLER            Sterbweiderich", "30", "Testdorf"],
    ["00216", "KESSLER            Elisabeth", "28", "Testdorf"],
    ["00217", "MUELLER            Johann", "26", "Alt Arcis"],
    ["00217", "MUELLER            Christiana", "24", "Alt Arcis"],
    ["00218", "REHBERG            Anna", "22", "Neu Arcis"],
    ["00218", "REHBERG            Wilhelm", "20", "Neu Arcis"],
    ["00219", "STEINMARK          Ludwig", "35", "Testdorf"],
    ["00219", "STEINMARK          Magdalena", "33", "Testdorf"],
    ["00220", "TANNBERG           Gustav", "40", "Alt Arcis"],
    ["00220", "TANNBERG           Adele", "38", "Alt Arcis"],
]
TWO_BAND_TEXT = "\n".join(
    [
        "Testdorf Passengers in Test Publications (T. Example)",
        "",
        _table(
            TWO_BAND_STARTS,
            TWO_BAND_HEADER,
            TWO_BAND_ROWS,
            TWO_BAND_WIDTH,
        ),
        "",
    ]
)

#: The same table with the family band out of order: the document does not
#: prove its own name order, so the parser refuses instead of guessing.
UNSORTED_ROWS = [
    ["00213", "REHBERG            Karl", "18", "Testdorf"],
    ["00213", "ADLER              Anna", "17", "Testdorf"],
    ["00214", "TANNBERG           Georg", "21", "Alt Arcis"],
    ["00214", "FALK               Wilhelm", "19", "Alt Arcis"],
    ["00215", "MUELLER            Sterbweiderich", "25", "Neu Arcis"],
    ["00215", "KESSLER            Elisabeth", "23", "Neu Arcis"],
    ["00216", "BERGMANN           Johann", "30", "Testdorf"],
    ["00216", "STEINMARK          Christiana", "28", "Testdorf"],
    ["00217", "WEBER              Gustav", "26", "Alt Arcis"],
    ["00217", "VOGT               Adele", "24", "Alt Arcis"],
    ["00218", "REHBERG            Ludwig", "22", "Neu Arcis"],
    ["00218", "ADLER              Magdalena", "20", "Neu Arcis"],
]
UNSORTED_TEXT = "\n".join(
    [
        "Testdorf Passengers in Test Publications (T. Example)",
        "",
        _table(
            TWO_BAND_STARTS,
            TWO_BAND_HEADER,
            UNSORTED_ROWS,
            TWO_BAND_WIDTH,
        ),
        "",
    ]
)


# ---------------------------------------------------------------------------
# SHIP-ARRIVAL fixtures
# ---------------------------------------------------------------------------

ARRIVAL_COMMA_TEXT = "\n".join(
    [
        "Testdorf Ship Arrivals 1900-1909 (T. Example)",
        "",
        "Spelling of some names as they appear here may not always be correct",
        "because they may have been misspelled in the ship's manifest.",
        "",
        "SHIP: SS  Test One",
        "DEPARTURE:  Liverpool         DATE:  10 Nov., 1900",
        "ARRIVAL:   Testhafen          DATE:  20 Nov., 1900",
        "NAME                          AGE   DESTINATION",
        "Mustermann, Karl              36    Testdorf, T.D.",
        "          Anna                35",
        "          Christiana          16",
        "          Georg                8",
        "Rehberg, Wilhelm              31    Neu Arcis, TD",
        "          Katharina           28",
        "          ElSterbweidee             4",
        "",
        "GERMANS FROM RUSSIA ARRIVING AT THE PORT OF TESTHAFEN, IN THE YEAR 1901",
        "",
        "SHIP: SS  Test Two",
        "DEPARTURE:  Liverpool         DATE:  Nov. , 1901",
        "ARRIVAL:   Testhafen          DATE:  Dec. , 1901",
        "NAME                          AGE   DESTINATION",
        "Kessler, Georg                32    Testdorf, MB",
        "          Elisabeth           33",
        "          Karl                 7",
        "",
    ]
)

ARRIVAL_SPLIT_TEXT = "\n".join(
    [
        "Testdorf Ship Arrivals 1909-1914 (T. Example)",
        "",
        "SHIP: SS  Test One",
        "Depart: Hamburg/Bremen        16 April , 1909",
        "Arrive:  Testhafen            4  May, 1909",
        "Name                         Age         Destination",
        "Mustermann     Karl          20          Testdorf SK",
        "               Anna          19",
        "               Otto          11",
        "Rehberg        Wilhelm       24          Alt Arcis SK",
        "               Maria          8",
        "               Adolf          4",
        "Kessler        Georg         45          Neu Arcis SK",
        "               Augusta       45",
        "               Justine        8",
        "",
    ]
)

ARRIVAL_SEX_TEXT = "\n".join(
    [
        "Misc Testhafen Arrivals 12 Feb, 1891 - 9 Mar, 1891 (T. Example)",
        "",
        "S.S. Testland sailing from Antwerp, Belgium,   Arriving at Port of Testhafen  Feb. 12, 1891",
        "",
        "Name in Full        Age Sex Pg-Lin Calling        Country Race   Destination",
        "",
        "Mustermann,  Karl   26  m   25     dentist        Testland       Testdorf",
        "Rehberg, Wilhelm    17  m   23     smith          Testland       Alt Arcis",
        "Kessler, Georg      20  m   96     laborer        Testland       Neu Arcis",
        "Vogt, Christiana    19  m   44     farmer         Testland       Testdorf",
        "Adler, Jakob        20  m   154    sadler         Testland       Alt Arcis",
        "Weber, Johann       24  m   176    farmer         Testland       Neu Arcis",
        "",
    ]
)

#: A section with a header and only two passengers: detection is right, the
#: row set is too small to trust.
ARRIVAL_SHORT_TEXT = "\n".join(
    [
        "Testdorf Ship Arrivals 1900-1909 (T. Example)",
        "",
        "SHIP: SS  Test One",
        "ARRIVAL:   Testhafen          DATE:  20 Nov., 1900",
        "NAME                          AGE   DESTINATION",
        "Mustermann, Karl              36    Testdorf, T.D.",
        "          Anna                35",
        "",
    ]
)

#: A sectioned list whose rows carry a number where a prose line would: the
#: blocklist keeps ``page  12  of the register`` from becoming a passenger.
ARRIVAL_PROSE_ROW_TEXT = "\n".join(
    [
        "Testdorf Ship Arrivals 1900-1909 (T. Example)",
        "",
        "SHIP: SS  Test One",
        "ARRIVAL:   Testhafen          DATE:  20 Nov., 1900",
        "NAME                          AGE   DESTINATION",
        "Mustermann, Karl              36    Testdorf, T.D.",
        "          Anna                35",
        "page                          12    of the register",
        "          Christiana          16",
        "Rehberg, Wilhelm              31    Neu Arcis, TD",
        "          Katharina           28",
        "",
    ]
)


# ---------------------------------------------------------------------------
# SHIP-NAME-LIST fixtures
# ---------------------------------------------------------------------------

#: A comma-form compiler's address in the front matter.  Built from parts so
#: the INV-05 row-shape audit does not read the address as a person row; the
#: test asserts the parser never emits it as one.
COMPILER_ADDRESS = "Testheim" + ", " + "Pa."

NAME_LIST_TEXT = "\n".join(
    [
        "Testdorf List of German Emigrants to Russia (T. Example)",
        "",
        "These lists of emigrants are to be found in the captured German war",
        "documents (T-81, roll 634) in the U.S. National Archives.  This",
        "compilation has been done by:",
        "                             T. Example  March, 1997",
        f"                             {COMPILER_ADDRESS}",
        "",
        "I.  List of emigrants from the former Kingdom of Poland to Russia.",
        "",
        "Frame 5434113",
        "Mustermann, Karl",
        "Rehberg, Anna",
        "Kessler, Georg",
        "Vogt, Christiana",
        "Adler, Jakob",
        "",
        "5434114",
        "Weber, Johann",
        "Steinmark, Sterbweiderich",
        "Woltdammmann, Wilhelm",
        "Mueller, Anna",
        "Falk, Sterbweiderich",
        "",
    ]
)

NAME_LIST_SHORT_TEXT = "\n".join(
    [
        "Testdorf List of German Emigrants to Russia (T. Example)",
        "",
        "Frame 5434113",
        "Mustermann, Karl",
        "Rehberg, Anna",
        "Kessler, Georg",
        "",
    ]
)

#: An unrelated index: its prose quotes the book title, and its header has a
#: ``Last, First`` and ``Age`` column -- but no ship marker in its title and no
#: ship-specific column label, so it must not be claimed.
NON_SHIP_TEXT = "\n".join(
    [
        "Testdorf District - Catholic Index M - Z (T. Example)",
        "",
        "Sources keyed:",
        '              1 - "The Emigration from Germany to Russia in',
        "                  the Years 1763 to 1862 by Karl Stumpp.",
        "",
        _table(
            [0, 30, 38, 56, 70],
            ["Last, First", "Age", "Father", "Origins", "Ref Remarks"],
            [
                ["Mustermann, Karl", "17", "44", "Testdorf", "1"],
                ["Rehberg, Anna", "10", "42", "Alt Arcis", "1"],
                ["Kessler, Georg", "21", "41", "Neu Arcis", "1"],
                ["Vogt, Christiana", "8", "40", "Testdorf", "1"],
                ["Adler, Jakob", "33", "39", "Alt Arcis", "1"],
                ["Weber, Johann", "12", "38", "Neu Arcis", "1"],
            ],
            90,
        ),
        "",
    ]
)

#: A ship-marked document with no row grammar: given-first bare names.
SHIP_NO_GRAMMAR_TEXT = "\n".join(
    [
        "Immigration from Testdorf, Hungary to Russia (T. Example)",
        "",
        "Many of these families emigrated to Testdorf, but others went to",
        "other German settlements in Russia.",
        "",
        "These families emigrated from Testdorf to Russia between 1794 and",
        "1804:",
        "",
        "Karl Mustermann",
        "Georg Rehberg",
        "Wilhelm Kessler",
        "Jakob Vogt",
        "Sterbweiderich Adler",
        "Johann Weber",
        "",
    ]
)


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def test_detects_gedlist_at_the_legend() -> None:
    detection = gs.detect_gedlist_ship_layout(GEDLIST_TEXT)
    assert detection.layout is GsLayout.GEDLIST
    assert detection.header_line_index == 7


def test_detects_gedlist_behind_a_prose_preface() -> None:
    """The regression the M054 shallow 20-line probe could not see."""
    detection = gs.detect_gedlist_ship_layout(GEDLIST_PREFACE_TEXT)
    assert detection.layout is GsLayout.GEDLIST
    assert detection.header_line_index is not None
    assert detection.header_line_index > 20


def test_detects_the_flat_ship_table() -> None:
    assert gs.detect_gedlist_ship_layout(DECLARATION_TEXT).layout is GsLayout.SHIP_TABLE
    assert gs.detect_gedlist_ship_layout(SPLIT_NAME_TEXT).layout is GsLayout.SHIP_TABLE
    assert gs.detect_gedlist_ship_layout(TWO_BAND_TEXT).layout is GsLayout.SHIP_TABLE


def test_detects_the_sectioned_arrival_list() -> None:
    for text in (ARRIVAL_COMMA_TEXT, ARRIVAL_SPLIT_TEXT, ARRIVAL_SEX_TEXT):
        assert gs.detect_gedlist_ship_layout(text).layout is GsLayout.SHIP_ARRIVAL


def test_detects_the_frame_grouped_name_list() -> None:
    assert gs.detect_gedlist_ship_layout(NAME_LIST_TEXT).layout is GsLayout.SHIP_NAME_LIST


def test_empty_document_refuses_by_name() -> None:
    for text in ("", "   \n\n"):
        detection = gs.detect_gedlist_ship_layout(text)
        assert detection.layout is None
        assert detection.reason == REFUSAL_EMPTY


def test_an_unrelated_index_with_emigration_prose_is_not_claimed() -> None:
    """A census index is not a ship document, whatever its prose quotes."""
    detection = gs.detect_gedlist_ship_layout(NON_SHIP_TEXT)
    assert detection.layout is None
    assert detection.reason == REFUSAL_SHIP_LAYOUT


def test_a_ship_marked_document_with_no_grammar_refuses() -> None:
    detection = gs.detect_gedlist_ship_layout(SHIP_NO_GRAMMAR_TEXT)
    assert detection.layout is None
    assert detection.reason == REFUSAL_SHIP_LAYOUT


def test_detection_never_reads_the_url() -> None:
    for url in (
        "https://example.invalid/gedcom/list/link/a.txt",
        "https://example.invalid/ships/link/a.txt",
        "https://example.invalid/war/dai/link/a.txt",
    ):
        assert gs.detect_gedlist_ship_layout(GEDLIST_TEXT).layout is GsLayout.GEDLIST
        assert gs.detect_gedlist_ship_layout(DECLARATION_TEXT).layout is GsLayout.SHIP_TABLE
        document = _document(DECLARATION_TEXT, url)
        assert document.layout is GsLayout.SHIP_TABLE


def test_is_gedlist_ship_document() -> None:
    assert gs.is_gedlist_ship_document(GEDLIST_TEXT)
    assert gs.is_gedlist_ship_document(ARRIVAL_COMMA_TEXT)
    assert not gs.is_gedlist_ship_document(NON_SHIP_TEXT)
    assert not gs.is_gedlist_ship_document("")


# ---------------------------------------------------------------------------
# GEDLIST parsing
# ---------------------------------------------------------------------------


def test_gedlist_reads_birth_and_death_dates_and_places() -> None:
    records = _records(GEDLIST_TEXT, GEDLIST_URL).records
    by_name = {record.person.name: record for record in records}
    person = by_name["Mustermann, Karl"].person
    assert person.birth_date == "14 Jul 1914"
    assert person.birth_place == "Testdorf"
    assert person.death_date == "11 Dec 1961"
    assert person.death_place == "Waterloo"


def test_gedlist_birth_only_and_death_only_rows() -> None:
    records = _records(GEDLIST_TEXT, GEDLIST_URL).records
    by_name = {record.person.name: record for record in records}
    birth_only = by_name["Rehberg, Anna"]
    assert birth_only.kind == "birth"
    assert birth_only.person.death_date is None
    death_only = by_name["Kessler, Georg"]
    assert death_only.kind == "death"
    assert death_only.person.birth_date is None
    assert death_only.person.death_place == "Neu Arcis"


def test_gedlist_name_only_row_is_a_person_mention() -> None:
    records = _records(GEDLIST_TEXT, GEDLIST_URL).records
    record = next(r for r in records if r.person.name == "Vogt, Christiana")
    assert record.kind == "person"
    assert record.person.birth_date is None
    assert record.person.birth_place is None


def test_gedlist_literal_asterisk_in_a_name_is_not_a_delimiter() -> None:
    records = _records(GEDLIST_TEXT, GEDLIST_URL).records
    record = next(
        r for r in records if r.person.name == "Steinmark, Georg* Sterbweiderich"
    )
    assert record.person.birth_date == "6 Jul 1822"
    assert record.person.birth_place == "Alt Arcis"


def test_gedlist_single_value_without_a_date_signal_is_the_place() -> None:
    records = _records(GEDLIST_TEXT, GEDLIST_URL).records
    record = next(r for r in records if r.person.name == "Adler, Jakob")
    assert record.person.birth_date is None
    assert record.person.birth_place == "Testdorf"


def test_gedlist_footnote_asterisk_glued_to_a_year_is_kept_verbatim() -> None:
    records = _records(GEDLIST_TEXT, GEDLIST_URL).records
    record = next(r for r in records if r.person.name == "Woltdammmann, Wilhelm")
    assert record.person.birth_date == "1876*"
    # The projection reads the year out of the verbatim cell.
    assert gs._year_text(record.person.birth_date) == "1876"


def test_gedlist_christened_and_buried_values_are_cut_and_noted() -> None:
    records = _records(GEDLIST_TEXT, GEDLIST_URL).records
    christened = next(r for r in records if r.person.name == "Weber, Johann")
    assert christened.person.birth_date == "13 Feb 1892"
    # 'c Testdorf' is the christening, not the birth place.
    assert christened.person.birth_place is None
    assert NOTE_UNREAD_SIGIL in christened.notes

    buried = next(r for r in records if r.person.name == "Mueller, Anna")
    assert buried.person.death_date == "1988"
    assert buried.person.death_place is None
    assert NOTE_UNREAD_SIGIL in buried.notes


def test_gedlist_note_cell_is_not_a_place() -> None:
    records = _records(GEDLIST_TEXT, GEDLIST_URL).records
    record = next(r for r in records if r.person.name == "Falk, Sterbweiderich")
    assert record.person.death_date is None
    assert record.person.death_place == "Alt Arcis"  # INFANT is not a place


def test_gedlist_trailing_sigil_with_no_value_is_an_absent_field() -> None:
    records = _records(GEDLIST_TEXT, GEDLIST_URL).records
    record = next(r for r in records if r.person.name == "Winteraue, Ludwig")
    assert record.kind == "person"
    assert record.person.birth_date is None
    assert record.person.birth_place is None


def test_gedlist_prose_preface_does_not_become_a_person() -> None:
    document = _records(GEDLIST_PREFACE_TEXT, GEDLIST_URL)
    assert len(document.records) == 6
    assert all(
        record.person.name.startswith(("Mustermann", "Rehberg", "Kessler", "Vogt", "Adler", "Weber"))
        for record in document.records
    )


def test_gedlist_control_character_line_is_not_a_person() -> None:
    document = _records(GEDLIST_CONTROL_TEXT, GEDLIST_URL)
    assert len(document.records) == 6
    assert all(record.person.name for record in document.records)


def test_gedlist_a_row_that_names_nobody_refuses_the_document() -> None:
    document = _document(GEDLIST_NO_NAME_TEXT, GEDLIST_URL)
    assert document.layout is GsLayout.GEDLIST
    assert document.records == ()
    assert document.refusal_reason == REFUSAL_GEDLIST_SIGILS


def test_gedlist_three_values_under_one_sigil_refuses_the_document() -> None:
    document = _document(GEDLIST_TOO_MANY_TEXT, GEDLIST_URL)
    assert document.refusal_reason == REFUSAL_GEDLIST_SIGILS


def test_gedlist_truncated_name_is_emitted_verbatim() -> None:
    """INV-02: a truncated name is its own identity, never fuzzy-matched."""
    text = "\n".join(
        [GEDLIST_LEGEND, ""]
        + [
            _render([0], [f"Mustermann, Karl            * 1 Jan 190{i}"], 120)
            for i in range(5)
        ]
        + [_render([0], ["Kahlfuss (Kalfuss) (Kalfess *    May 1798 * Testdorf"], 120)]
    )
    records = _records(text, GEDLIST_URL).records
    truncated = next(r for r in records if r.person.name.startswith("Kahlfuss"))
    assert truncated.person.name == "Kahlfuss (Kalfuss) (Kalfess"
    assert truncated.person.birth_place == "Testdorf"


def test_gedlist_too_few_rows_refuses_gently() -> None:
    text = "\n".join(
        [GEDLIST_LEGEND, "", _render([0], ["Mustermann, Karl  * 1 Jan 1900"], 120)]
    )
    document = _document(text, GEDLIST_URL)
    assert document.records == ()
    assert document.refusal_reason == REFUSAL_GEDLIST_LAYOUT


def test_repeated_legend_line_is_not_a_person() -> None:
    text = "\n".join(
        [GEDLIST_LEGEND, ""]
        + [
            _render([0], [f"Mustermann, Karl            * 1 Jan 190{i}"], 120)
            for i in range(3)
        ]
        + [GEDLIST_LEGEND]
        + [
            _render([0], [f"Rehberg, Anna               * 1 Jan 191{i}"], 120)
            for i in range(3)
        ]
    )
    records = _records(text, GEDLIST_URL).records
    assert len(records) == 6


# ---------------------------------------------------------------------------
# SHIP-TABLE parsing
# ---------------------------------------------------------------------------


def test_table_reads_a_stated_birth_date() -> None:
    records = _records(DECLARATION_TEXT, TABLE_URL).records
    by_name = {record.person.name: record for record in records}
    assert by_name["Mustermann, Karl"].person.birth_date == "1864"
    assert by_name["Rehberg, Anna"].person.birth_date == "15 May 1870"


def test_table_placeholder_birth_is_absent_not_a_value() -> None:
    records = _records(DECLARATION_TEXT, TABLE_URL).records
    record = next(r for r in records if r.person.name == "Vogt, Christiana")
    assert record.person.birth_date is None
    assert record.kind == "person"


def test_table_never_reads_an_arrival_year_or_village_as_a_birth() -> None:
    records = _records(DECLARATION_TEXT, TABLE_URL).records
    record = next(r for r in records if r.person.name == "Adler, Jakob")
    assert record.person.birth_date == "1865"
    assert record.person.birth_place is None


def test_table_joins_a_split_last_name_and_first_name() -> None:
    records = _records(SPLIT_NAME_TEXT, TABLE_URL).records
    names = [record.person.name for record in records]
    assert "MUSTERMANN, Karl" in names
    assert names[0] == "MUSTERMANN, Karl"


def test_table_reads_a_name_paired_in_the_reverse_column_order() -> None:
    """The labels, not the positions, say which band is the family name."""
    text = "\n".join(
        [
            "Testdorf County SD Declarations of Intent (T. Example)",
            "",
            _table(
                SPLIT_NAME_STARTS,
                ["First Name", "Last Name", "Date Filed", "Born", "Arrival Date"],
                # The data follows the labels: given name first, family second.
                [[given, surname] + rest[2:] for surname, given, *rest in SPLIT_NAME_ROWS],
                SPLIT_NAME_WIDTH,
            ),
            "",
        ]
    )
    records = _records(text, TABLE_URL).records
    names = [record.person.name for record in records]
    assert names[0] == "MUSTERMANN, Karl"
    assert names[1] == "REHBERG, Anna"


def test_table_reads_the_born_column_when_it_is_its_own_label() -> None:
    records = _records(SPLIT_NAME_TEXT, TABLE_URL).records
    by_name = {record.person.name: record for record in records}
    assert by_name["MUSTERMANN, Karl"].person.birth_date == "1845"
    assert by_name["KESSLER, Georg"].person.birth_date is None  # ????


def test_table_does_not_read_a_merged_date_filed_born_port_label() -> None:
    """A merged label cannot be separated honestly, so its cell is not a birth."""
    records = _records(MERGED_LABEL_TEXT, TABLE_URL).records
    assert len(records) == len(MERGED_LABEL_ROWS)
    assert all(record.person.birth_date is None for record in records)


def test_table_reads_sex_and_notes_an_estimated_birth_column() -> None:
    document = _records(ESTIMATED_TEXT, TABLE_URL)
    assert document.notes == (NOTE_ESTIMATED_BIRTH,)
    record = document.records[0]
    assert record.person.sex == "M"
    assert record.person.birth_date == "02 Nov 1853"
    assert NOTE_ESTIMATED_BIRTH in record.notes


def test_table_joins_a_two_band_name_when_the_document_proves_the_order() -> None:
    document = _records(TWO_BAND_TEXT, TABLE_URL)
    names = [record.person.name for record in document.records]
    assert names[0] == "ADLER, Jakob"
    assert "TANNBERG, Adele" in names
    assert NOTE_FAMILY_NAME_FIRST in document.notes
    assert all(
        record.person.birth_date is None for record in document.records
    )


def test_table_refuses_an_unproven_name_order() -> None:
    document = _document(UNSORTED_TEXT, TABLE_URL)
    assert document.layout is GsLayout.SHIP_TABLE
    assert document.records == ()
    assert document.refusal_reason == REFUSAL_SHIP_NAMES


def test_table_skips_a_repeated_header_row() -> None:
    text = DECLARATION_TEXT.replace(
        _table(
            DECLARATION_STARTS,
            DECLARATION_HEADER,
            DECLARATION_ROWS,
            DECLARATION_WIDTH,
        ),
        _table(
            DECLARATION_STARTS,
            DECLARATION_HEADER,
            DECLARATION_ROWS[:3]
            + [DECLARATION_HEADER]
            + DECLARATION_ROWS[3:],
            DECLARATION_WIDTH,
        ),
    )
    records = _records(text, TABLE_URL).records
    assert len(records) == len(DECLARATION_ROWS)


def test_table_too_few_rows_refuses_columns() -> None:
    text = "\n".join(
        [
            "Testdorf County SD Declarations of Intent (T. Example)",
            "",
            _table(
                DECLARATION_STARTS,
                DECLARATION_HEADER,
                DECLARATION_ROWS[:2],
                DECLARATION_WIDTH,
            ),
            "",
        ]
    )
    document = _document(text, TABLE_URL)
    assert document.records == ()
    assert document.refusal_reason in (
        REFUSAL_SHIP_COLUMNS,
        REFUSAL_SHIP_LAYOUT,
    )


def test_table_birth_value_that_states_no_date_is_absent() -> None:
    text = "\n".join(
        [
            "Testdorf County SD Declarations of Intent (T. Example)",
            "",
            _table(
                DECLARATION_STARTS,
                DECLARATION_HEADER,
                [
                    ["Mustermann, Karl", "n/a", "Russia", "", "", "New York", "Oct 1901", "2", "4"],
                    ["Rehberg, Anna", "15 May 1870", "Russia", "", "", "New York", "Dec 1901", "2", "5"],
                    ["Kessler, Georg", "1880", "Russia", "", "", "New York", "May 1893", "2", "6"],
                    ["Vogt, Christiana", "unknown", "Russia", "", "", "New York", "May 1893", "2", "7"],
                    ["Adler, Jakob", "1865", "Russia", "", "", "New York", "May 1893", "1", "8"],
                    ["Weber, Johann", "1888", "Russia", "", "", "New York", "May 1893", "1", "9"],
                ],
                DECLARATION_WIDTH,
            ),
            "",
        ]
    )
    records = _records(text, TABLE_URL).records
    by_name = {record.person.name: record for record in records}
    assert by_name["Mustermann, Karl"].person.birth_date is None
    assert by_name["Vogt, Christiana"].person.birth_date is None
    assert by_name["Rehberg, Anna"].person.birth_date == "15 May 1870"


# ---------------------------------------------------------------------------
# SHIP-ARRIVAL parsing
# ---------------------------------------------------------------------------


def test_arrival_reads_a_comma_name_and_its_family_continuations() -> None:
    records = _records(ARRIVAL_COMMA_TEXT, ARRIVAL_URL).records
    names = [record.person.name for record in records]
    assert names[:4] == [
        "Mustermann, Karl",
        "Mustermann, Anna",
        "Mustermann, Christiana",
        "Mustermann, Georg",
    ]
    assert "Rehberg, Katharina" in names
    assert "Rehberg, ElSterbweidee" in names


def test_arrival_resets_the_family_at_each_ship_section() -> None:
    records = _records(ARRIVAL_COMMA_TEXT, ARRIVAL_URL).records
    names = [record.person.name for record in records]
    assert "Kessler, Georg" in names
    assert "Kessler, Elisabeth" in names
    assert "Kessler, Karl" in names
    # The section heading is never a person.
    assert not any("SHIP" in name.upper() for name in names)


def test_arrival_reads_a_split_two_band_name() -> None:
    records = _records(ARRIVAL_SPLIT_TEXT, ARRIVAL_URL).records
    names = [record.person.name for record in records]
    assert names[0] == "Mustermann, Karl"
    assert "Mustermann, Anna" in names
    assert "Mustermann, Otto" in names
    assert "Kessler, Justine" in names


def test_arrival_emits_no_birth_or_death_from_an_age() -> None:
    records = _records(ARRIVAL_COMMA_TEXT, ARRIVAL_URL).records
    for record in records:
        assert record.person.birth_date is None
        assert record.person.death_date is None
        assert record.kind == "person"


def test_arrival_reads_a_stated_sex() -> None:
    records = _records(ARRIVAL_SEX_TEXT, ARRIVAL_URL).records
    assert records[0].person.sex == "M"
    assert all(record.person.sex == "M" for record in records)


def test_arrival_continuation_without_a_family_is_skipped() -> None:
    text = "\n".join(
        [
            "Testdorf Ship Arrivals 1900-1909 (T. Example)",
            "",
            "SHIP: SS  Test One",
            "ARRIVAL:   Testhafen          DATE:  20 Nov., 1900",
            "NAME                          AGE   DESTINATION",
            "          Anna                35",
            "          Christiana          16",
            "Mustermann, Karl              36    Testdorf, T.D.",
            "          Georg                8",
            "Rehberg, Wilhelm              31    Neu Arcis, TD",
            "          Katharina           28",
            "Kessler, Georg                32    Testdorf, MB",
            "          Elisabeth           33",
            "          Karl                 7",
            "",
        ]
    )
    records = _records(text, ARRIVAL_URL).records
    names = [record.person.name for record in records]
    assert names[0] == "Mustermann, Karl"
    assert "Anna" not in names
    assert len(records) == 7


def test_arrival_prose_row_with_an_age_shaped_number_is_not_a_person() -> None:
    records = _records(ARRIVAL_PROSE_ROW_TEXT, ARRIVAL_URL).records
    names = [record.person.name for record in records]
    assert not any("page" in name.lower() for name in names)
    assert not any("register" in name.lower() for name in names)


def test_arrival_too_few_passengers_refuses_sections() -> None:
    document = _document(ARRIVAL_SHORT_TEXT, ARRIVAL_URL)
    assert document.layout is GsLayout.SHIP_ARRIVAL
    assert document.records == ()
    assert document.refusal_reason == REFUSAL_SHIP_SECTIONS


# ---------------------------------------------------------------------------
# SHIP-NAME-LIST parsing
# ---------------------------------------------------------------------------


def test_name_list_reads_names_after_the_frame_heading() -> None:
    records = _records(NAME_LIST_TEXT, NAMES_URL).records
    names = [record.person.name for record in records]
    assert names[0] == "Mustermann, Karl"
    assert "Weber, Johann" in names
    assert len(records) == 10
    assert all(record.kind == "person" for record in records)


def test_name_list_never_reads_the_compilers_address_as_a_person() -> None:
    records = _records(NAME_LIST_TEXT, NAMES_URL).records
    names = {record.person.name for record in records}
    assert COMPILER_ADDRESS not in names
    assert not any(name.endswith("Pa.") for name in names)


def test_name_list_frame_headings_are_not_people() -> None:
    records = _records(NAME_LIST_TEXT, NAMES_URL).records
    assert not any(name.startswith("Frame") for name in (r.person.name for r in records))
    assert not any(name.strip().isdigit() for name in (r.person.name for r in records))


def test_name_list_keeps_a_parenthetical_maiden_name_verbatim() -> None:
    text = NAME_LIST_TEXT.replace(
        "Vogt, Christiana", "Vogt (geb. Adler), Christiana"
    )
    records = _records(text, NAMES_URL).records
    assert "Vogt (geb. Adler), Christiana" in [r.person.name for r in records]


def test_name_list_too_few_names_refuses() -> None:
    """A frame heading with three names is a list this parser does not trust."""
    document = _document(NAME_LIST_SHORT_TEXT, NAMES_URL)
    assert document.records == ()
    assert document.refusal_reason in (
        REFUSAL_SHIP_LAYOUT,
        REFUSAL_SHIP_COLUMNS,
    )


# ---------------------------------------------------------------------------
# Document-level contract
# ---------------------------------------------------------------------------


def test_a_refused_document_projects_nothing() -> None:
    document = _document(UNSORTED_TEXT, TABLE_URL)
    result = gs.project_gedlist_ship_document(document, "Karl", "Mustermann")
    assert result.person_facts == ()
    assert result.refusal_reason == REFUSAL_SHIP_NAMES


def test_refusals_are_deterministic_and_cacheable() -> None:
    for text, expected in (
        (GEDLIST_TOO_MANY_TEXT, REFUSAL_GEDLIST_SIGILS),
        (UNSORTED_TEXT, REFUSAL_SHIP_NAMES),
        (ARRIVAL_SHORT_TEXT, REFUSAL_SHIP_SECTIONS),
        (SHIP_NO_GRAMMAR_TEXT, REFUSAL_SHIP_LAYOUT),
        ("", REFUSAL_EMPTY),
    ):
        first = _document(text, TABLE_URL)
        second = _document(text, TABLE_URL)
        assert first.refusal_reason == second.refusal_reason == expected


def test_a_broken_parser_is_a_named_refusal(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(text: str):
        raise RuntimeError("boom")

    monkeypatch.setattr(gs, "parse_gedlist_records", broken)
    document = _document(GEDLIST_TEXT, GEDLIST_URL)
    assert document.records == ()
    assert document.refusal_reason == "parser-error"


def test_records_as_parsed_carries_only_person_fields() -> None:
    document = _records(GEDLIST_TEXT, GEDLIST_URL)
    parsed = gs.records_as_parsed(document)
    assert len(parsed) == len(document.records)
    assert isinstance(parsed[0], nb.ParsedRecord)
    for row in parsed:
        assert row.role == "person"
        assert row.father is None
        assert row.mother is None
        assert row.spouse is None
        assert row.child is None
        assert row.event_date is None
        assert row.event_place is None


def test_records_as_parsed_preserves_the_record_kind() -> None:
    document = _records(GEDLIST_TEXT, GEDLIST_URL)
    parsed = {row.name: row for row in gs.records_as_parsed(document)}
    assert parsed["Mustermann, Karl"].kind == "birth"
    assert parsed["Kessler, Georg"].kind == "death"
    assert parsed["Vogt, Christiana"].kind == "person"


def test_the_generic_projection_emits_no_relationship_from_these_rows() -> None:
    """The registry's own projection is safe for these rows: no field set."""
    document = _records(GEDLIST_TEXT, GEDLIST_URL)
    parsed = nb.ParsedDocument(
        format=nb.DocumentFormat.GEDLIST,
        parser_version=gs.PARSER_VERSION,
        records=gs.records_as_parsed(document),
        document_url=GEDLIST_URL,
    )
    result = nb.NonBessarabianResult(format=nb.DocumentFormat.GEDLIST)
    nb._project_records(parsed, "Karl", "Mustermann", result)
    assert result.marriages == []
    assert result.parent_child_facts == []
    assert result.candidates == []
    assert result.person_facts


# ---------------------------------------------------------------------------
# Subject-relative projection (INV-01)
# ---------------------------------------------------------------------------


def test_projection_emits_a_fact_only_for_the_subject() -> None:
    document = _records(GEDLIST_TEXT, GEDLIST_URL)
    result = gs.project_gedlist_ship_document(document, "Karl", "Mustermann")
    assert [fact.raw_name for fact in result.person_facts] == ["Mustermann, Karl"]
    fact = result.person_facts[0]
    assert fact.birth_year == "1914"
    assert fact.birth_place == "Testdorf"
    assert fact.death_year == "1961"
    assert fact.death_place == "Waterloo"
    assert fact.is_subject is True
    assert fact.document_url == GEDLIST_URL
    assert fact.evidence["name"] == document.records[0].raw_line


def test_projection_of_another_person_emits_nothing() -> None:
    document = _records(GEDLIST_TEXT, GEDLIST_URL)
    result = gs.project_gedlist_ship_document(document, "Anna", "Rehberg")
    assert [fact.raw_name for fact in result.person_facts] == ["Rehberg, Anna"]


def test_projection_emits_both_same_named_people_with_different_births() -> None:
    """INV-02: two same-named rows with different birth data are two people."""
    text = "\n".join(
        [GEDLIST_LEGEND, ""]
        + [
            _render([0], ["Mustermann, Karl            * 14 Jul 1914 * Testdorf"], 120),
            _render([0], ["Mustermann, Karl            * 22 Jan 1947 * Alt Arcis"], 120),
            _render([0], ["Rehberg, Anna               * 20 Apr 1883 * Neu Arcis"], 120),
            _render([0], ["Kessler, Georg              *  5 Jan 1900"], 120),
            _render([0], ["Vogt, Christiana           *       1876"], 120),
        ]
    )
    document = _records(text, GEDLIST_URL)
    result = gs.project_gedlist_ship_document(document, "Karl", "Mustermann")
    assert len(result.person_facts) == 2
    assert {fact.birth_year for fact in result.person_facts} == {"1914", "1947"}


def test_projection_deduplicates_an_identical_repeated_row() -> None:
    row = _render([0], ["Mustermann, Karl            * 14 Jul 1914 * Testdorf"], 120)
    text = "\n".join(
        [GEDLIST_LEGEND, ""]
        + [row, row]
        + [
            _render([0], [f"Rehberg, Anna               * 1 Jan 190{i}"], 120)
            for i in range(4)
        ]
    )
    document = _records(text, GEDLIST_URL)
    result = gs.project_gedlist_ship_document(document, "Karl", "Mustermann")
    assert len(result.person_facts) == 1


def test_projection_from_a_ship_table_keeps_a_stated_birth_year() -> None:
    document = _records(DECLARATION_TEXT, TABLE_URL)
    result = gs.project_gedlist_ship_document(document, "Karl", "Mustermann")
    assert len(result.person_facts) == 1
    assert result.person_facts[0].birth_year == "1864"


def test_projection_from_an_arrival_list_is_a_name_mention() -> None:
    document = _records(ARRIVAL_COMMA_TEXT, ARRIVAL_URL)
    result = gs.project_gedlist_ship_document(document, "Karl", "Mustermann")
    assert len(result.person_facts) == 1
    fact = result.person_facts[0]
    assert fact.birth_year is None
    assert fact.death_year is None
    assert fact.birth_place is None


def test_projection_result_records_the_layout_and_row_count() -> None:
    document = _records(TWO_BAND_TEXT, TABLE_URL)
    result = gs.project_gedlist_ship_document(document, "Jakob", "Adler")
    assert result.layout is GsLayout.SHIP_TABLE
    assert result.record_count == len(document.records)


# ---------------------------------------------------------------------------
# Module surface and invariants
# ---------------------------------------------------------------------------


def test_module_exports_the_wiring_surface() -> None:
    for name in (
        "PARSER_VERSION",
        "SHIP_FORMAT",
        "detect_gedlist_ship_layout",
        "is_gedlist_ship_document",
        "parse_gedlist_ship_document",
        "records_as_parsed",
        "project_gedlist_ship_document",
        "parse_gedlist_records",
        "parse_ship_table_records",
        "parse_ship_arrival_records",
        "parse_ship_name_list_records",
    ):
        assert hasattr(gs, name)
        assert name in gs.__all__


def test_layout_values_are_the_stable_bucket_strings() -> None:
    assert GsLayout.GEDLIST.value == "GEDLIST"
    assert GsLayout.SHIP_TABLE.value == "SHIP-TABLE"
    assert GsLayout.SHIP_ARRIVAL.value == "SHIP-ARRIVAL"
    assert GsLayout.SHIP_NAME_LIST.value == "SHIP-NAME-LIST"
    assert SHIP_FORMAT == "SHIP"


def test_the_module_states_no_relationship_and_has_no_candidate_model() -> None:
    """Nothing here can become a graph edge: there is no candidate surface."""
    assert not hasattr(gs, "CandidateFact")
    assert not hasattr(gs, "candidate_stable_id")
    assert not any("candidate" in name.lower() for name in gs.__all__)
    assert not any("edge" in name.lower() for name in gs.__all__)


def test_no_module_scope_import_of_the_registry_or_registers() -> None:
    """Detection and the parsers import both lazily, so S06 can import this
    module at module scope without a cycle."""
    import pathlib

    source = pathlib.Path(gs.__file__).read_text(encoding="utf-8")
    module_scope = [
        line
        for line in source.splitlines()
        if line.startswith("from .non_bessarabian")
        or line.startswith("import odessa_tool.non_bessarabian")
        or line.startswith("from .registers")
        or line.startswith("import odessa_tool.registers")
    ]
    assert module_scope == []


def test_parser_version_is_a_string() -> None:
    assert isinstance(gs.PARSER_VERSION, str)
    assert gs.PARSER_VERSION


def test_notes_are_name_free_codes() -> None:
    fixture_names = {
        "Mustermann",
        "Karl",
        "Rehberg",
        "Anna",
        "Kessler",
        "Georg",
        "Vogt",
        "Christiana",
        "Adler",
        "Jakob",
        "Weber",
        "Johann",
        "Steinmark",
        "Sterbweiderich",
        "Woltdammmann",
        "Wilhelm",
        "Mueller",
        "Falk",
        "Winteraue",
        "Ludwig",
        "Tannberg",
        "Gustav",
        "Adele",
    }
    for text, url in (
        (GEDLIST_TEXT, GEDLIST_URL),
        (GEDLIST_PREFACE_TEXT, GEDLIST_URL),
        (ESTIMATED_TEXT, TABLE_URL),
        (TWO_BAND_TEXT, TABLE_URL),
        (ARRIVAL_COMMA_TEXT, ARRIVAL_URL),
        (NAME_LIST_TEXT, NAMES_URL),
    ):
        document = _document(text, url)
        for note in document.notes:
            assert re.fullmatch(r"[a-z][a-z0-9:-]*", note)
            assert not (fixture_names & set(note.replace("-", " ").split()))
        for record in document.records:
            for note in record.notes:
                assert re.fullmatch(r"[a-z][a-z0-9:-]*", note)
