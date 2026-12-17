"""The Gedlist and Ship & Immigration layouts that have a grammar (M071/S04).

``docs/open_tasks.md`` section 50 measures the non-Bessarabian gap at 551
blood-relative person-document records, of which the **Gedlist Files** (26
records) and **Ship and Immigration Records** (26 records) categories are
100 % uncovered.  ``docs/vital_record_formats.md`` section 2 shows why the two
categories need different answers:

* **Gedlist Files** is one format repeated -- the sigil list, whose legend line
  ``* = Born, + = Died`` needs no column geometry at all.  ``non_bessarabian``
  already reads it (M054), but on the real corpus that parser refuses a
  quarter of the documents (section 55's yield census measured 4 of 16) and
  its detection only looks 20 lines into the document.  This module replaces
  that coverage with one parser that reads every document in the family.
* **Ship and Immigration Records** is *not* one format.  It is emigration and
  passenger *indexes* (a flat person table with a name column and, sometimes,
  a stated birth date or sex), ship *arrival lists* (a section per ship with a
  ``NAME / AGE / DESTINATION`` header and continuation rows for a family's
  other members), and heading-grouped *bare name lists* (frame numbers, then
  ``Surname, Given`` lines).  This module reads those three grammars and
  refuses the rest by name.

Layouts
-------
* **GEDLIST** -- ``Surname, Given * <birth date> * <birth place> + <death
  date> + <death place>``, any value absent.  The sigils are the delimiter, so
  no column geometry is needed.  ``c`` (christened) and ``b`` (buried) are on
  the document's own legend but have no field in the record model: a value
  that carries one is cut at that marker and the marker is recorded as the
  name-free note ``gedlist-unread-sigil`` -- the christening/burial data is
  *not read*, and it is not absorbed into the birth/death place either.
* **SHIP-TABLE** -- a flat columnar index (a declaration of intent, an
  emigration index, a passenger index, a passenger master list).  The name
  column is the leftmost name-labelled column, plus the columns immediately
  after it that are also name-labelled (the split ``Last Name`` + ``First
  Name`` pair).  A ``Born``/``Birth Date`` column is read only when its label
  is *only* that phrase -- a merged label such as ``Date Filed Born Port``
  cannot be separated honestly and is left unread.  A ``Sex`` column is read.
* **SHIP-ARRIVAL** -- a sectioned passenger list: a per-ship section
  (``SHIP:``/``Depart:``/``Arrive:``/``S.S. ...``) followed by a
  ``Name ... Age ...`` header and its rows.  A row with no family name is a
  continuation of the previous family group and inherits its surname.
* **SHIP-NAME-LIST** -- a heading- or frame-grouped list of comma-form names
  with no other data (the Hopf frame lists).

What a record emits
--------------------
Every record states **one person and at most that person's own birth/death or
sex**.  Neither family states a relationship this module reads: GEDLIST has no
parent or spouse columns and no kin words, the ship indexes state a passenger
and a ship, and the two relationship-bearing columns the corpus does print
(the Mennonite index's ``Spouse RIN`` / ``Parent RIN``) are *record indices*
into the same file, not names -- resolving them is a within-document graph
this module deliberately does not build.  So there is **no edge, no
CandidateFact and no review gate** here: nothing this module emits can become
a graph relationship.

INV-01 and INV-02
-----------------
Projection is subject-relative: only a record whose own name is the crawl
subject emits a ``PersonFact``.  A row naming somebody else is that person's
statement and their own visit Siedkamp read it.

Nothing is repaired and no two spellings are compared (INV-02): a truncated
name is emitted verbatim as its own identity, so a conservative duplicate for
a human to merge beats a wrong merge.  The one naming decision this module
makes is structural, never similarity-based: where a document splits a name
over two bands, the *document's own* band order is preserved as
``Family, Given`` (the form every downstream identity helper reads), and for a
single band that prints both parts the document must first prove its order --
the passenger master list is alphabetised by its first token, and an arrival
list's continuation rows only make sense if the group's first token is the
shared family name.  A document that does not meet that structural test refuses
``ship-names-unseparated`` instead of guessing.

Detection
---------
Content only; the URL is provenance.  A document must print either the GEDLIST
legend or a ship/emigration marker (in its own title area, or a ship-specific
column label in its header) before any row grammar is trusted.  That gate is
what keeps a Beresan census index, a confirmation register and a Polish
landowners list -- all of which carry the words *emigration* or *arrival* in
their prose, and one of which has a ``Last, First / Age / Father`` header --
out of this bucket.

Wiring (S06 owns it)
--------------------
Nothing here is wired into detection or the crawl by this module.

1. **Consult** :func:`detect_gedlist_ship_layout` **before** the registry's
   generic branches.  The registry's own GEDLIST probe looks only
   :data:`~odessa_tool.non_bessarabian._GEDLIST_SCAN_LINES` (20) lines in, and
   the measured real corpus puts the legend at line 25-196; that shallow scan
   is the whole reason six documents currently classify ``UNKNOWN``
   (``conflicting-headers``).  Ship arrival lists also look like ``OTHERH``
   tables and ship indexes like ``PROSE`` to the registry.
   Order this module *before* :func:`~odessa_tool.parsers_war.detect_war_layout`
   for the one document both can claim (S03's own wiring note: the real Hopf
   emigration index published under ``ships`` reads as ``WAR-INDEX``, a
   name-mention only, while this module reads it as a full index row).
2. **Register the GEDLIST parser** for ``DocumentFormat.GEDLIST`` (replacing
   the shallower ``_parse_gedlist_records``), and add a ``DocumentFormat.SHIP``
   value for the ship bucket (this module exports ``SHIP_FORMAT = "SHIP"``).
3. **Use the adapters.**  :func:`records_as_parsed` produces
   ``non_bessarabian.ParsedRecord`` rows with only person fields set, so the
   generic record projection is sufficient and safe (it can never emit an
   edge from these rows), or dispatch to
   :func:`project_gedlist_ship_document` for the module's own projection.
4. **Bump ``non_bessarabian.PARSER_VERSION``.**  These documents are cached
   today under ``UNKNOWN``/``PROSE``/``OTHERH`` with no records; a cache hit
   returns the old classification without re-sniffing, so the bump is what
   lets the new detection ever see them.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from enum import Enum
from typing import Sequence

from .months import MONTH_ONLY_RE

logger = logging.getLogger("odessa")

#: Parser-version stamp.  Fold it into ``non_bessarabian.PARSER_VERSION`` at
#: wiring time: the parsed-document cache keys on that value.
PARSER_VERSION = "1"

#: ``CandidateFact.format`` carries a plain string (D200), so the module names
#: its bucket value.  S06 maps it onto the registry's ``DocumentFormat``.
SHIP_FORMAT = "SHIP"

#: Bucket-level refusals.  Each names a property of the document, so the same
#: bytes always refuse the same way and the answer is cacheable.
REFUSAL_EMPTY = "empty-document"
REFUSAL_GEDLIST_SIGILS = "gedlist-sigils-unreliable"
REFUSAL_GEDLIST_LAYOUT = "gedlist-layout-unreadable"
REFUSAL_SHIP_LAYOUT = "ship-layout-unreadable"
REFUSAL_SHIP_COLUMNS = "ship-columns-unreliable"
REFUSAL_SHIP_NAMES = "ship-names-unseparated"
REFUSAL_SHIP_SECTIONS = "ship-sections-unreliable"

#: Name-free per-record/document notes.  They never carry a name.
NOTE_UNREAD_SIGIL = "gedlist-unread-sigil"
NOTE_ESTIMATED_BIRTH = "ship-birth-date-estimated"
NOTE_FAMILY_NAME_FIRST = "ship-family-name-first"

#: How far into a document the GEDLIST legend is looked for.  The measured
#: real corpus puts it at line 17-196 (the 196 is a prose-prefixed church-book
#: compilation), so 400 keeps a margin without scanning a second table.
_GEDLIST_LEGEND_SCAN = 400

#: The legend line every document in the family carries.  Detection requires
#: both halves on one line.
_GEDLIST_LEGEND = ("* = Born", "+ = Died")

#: A standalone ``*``/``+`` sigil: whitespace before it, and whitespace or the
#: end of line after it.  A ``*`` glued to a name (``Georg* Friedrich``, a
#: footnote marker) or to a year (``1876*``) is *not* a delimiter and stays in
#: the value it belongs to.
_GEDLIST_SIGIL_RE = re.compile(r"\s+([*+])(?=\s|$)")

#: A standalone ``c``/``b`` marker inside a sigil value.  On GEDLIST's own
#: legend these mean *christened* and *buried*; the record model has no field
#: for either, so the value is cut here and the marker is noted unread.
_GEDLIST_UNREAD_MARKER_RE = re.compile(r"\s+[cb](?=\s)")

#: How far into a document its title/front matter is looked for.
_SHIP_TITLE_SCAN = 60

#: How far into a document a flat table's header may sit.  The measured worst
#: case is line 96 (the Mennonite index's two-line header).
_SHIP_HEADER_SCAN = 160

#: How far into a document an arrival list's first section header may sit.
_SHIP_ARRIVAL_HEADER_SCAN = 400

#: A ship/emigration marker in the document's own title area.  These are the
#: collection's own words, printed by every real document in the corpus.
_TITLE_MARKER_RE = re.compile(
    r"(?i)\b(?:emigrants?|emigration|immigration|auswanderung|ostwanderung"
    r"|passengers?|ships?|arrivals?|declarations?\s+of\s+intent|naturalization)\b"
)

#: A column label that only a ship/emigration index prints.  Used as the gate
#: when the title area itself is not marked (a header can still prove the
#: family), and never as a reason to trust a register header.
_SHIP_LABEL_RE = re.compile(
    r"(?i)\b(?:shipno|ship|ships|arrivals?|departure|depart|date\s+filed"
    r"|emig|to\s+where|passengers?|destination|port)\b"
)

#: A per-ship section line in an arrival list.
_SECTION_RE = re.compile(
    r"(?i)^\s*(?:S\.S\.|SHIP\s*:|DEPART(?:URE)?\s*:|ARRIV(?:AL)?\s*:)"
)

#: A frame/heading line in a bare name list: a ``Frame <number>`` label or a
#: bare long number (the frame the following names were read from).
_FRAME_LINE_RE = re.compile(r"^\s*(?:Frame\s+)?\d{5,}\s*$")

#: An arrival list's per-section column header names a person and an age.
_NAME_LABELS = frozenset(
    {
        "name",
        "name in full",
        "surname",
        "last name",
        "last, first",
        "last, first name",
        "surname, given name",
        "first name",
        "given name",
        "emigrant",
    }
)

#: A birth column is read only when its label is *only* that phrase: a merged
#: label ("Date Filed Born Port", "Age Occupation") cannot be separated
#: honestly, and reading it would hand the row's date to the birth field.
_BIRTH_LABELS = frozenset(
    {
        "born",
        "birth date",
        "date of birth",
        "birth year",
        "year of birth",
        "geboren",
        "geb.",
    }
)

_SEX_LABEL = "sex"

#: A GEDLIST sigil value that is a note, not a date or a place.  The corpus
#: prints these in either slot (``+      INFANT + Lawrence``, ``*  6 Oct 1853
#: * child``), and exporting one as a birth/death place would hand the graph a
#: note where it expects a place.  Such a cell reads as absent.
_GEDLIST_NOTE_CELLS = frozenset(
    {
        "infant",
        "child",
        "baby",
        "twin",
        "stillborn",
        "unmarried",
        "single",
        "unknown",
        "no entry",
    }
)

#: A cell that names nobody: the transcriber's placeholder forms.
_PLACEHOLDER_CELLS = frozenset(
    {
        "",
        "-",
        "--",
        "---",
        "?",
        "??",
        "???",
        "____",
        "_____",
        "n/a",
        "none",
        "unknown",
    }
)

#: A dashed/underscored rule line (``----- ----- ----``), never a row.
_RULE_RE = re.compile(r"^[\s\-=_*.·]+$")

#: An age token as the arrival lists print it: whole years, months (``m8`` or
#: ``4 m.``), a decimal infant age, ``inf``, or the transcriber's ``?``.
_AGE_RE = re.compile(r"^(?:\d{1,3}|m\d{1,2}|\d{1,3}\.\d{1,2}|inf|Inf|\?)$")

#: The year a stated date carries.  Four digits with no adjacent digit.
_YEAR_RE = re.compile(r"(?<!\d)(1[4-9]\d\d|20\d\d)(?!\d)")

#: A month token, used only to decide whether a *single* GEDLIST sigil value
#: is a date or a place (a value with neither a year nor a month cannot be a
#: date, so it is the place).
_MONTH_RE = re.compile(MONTH_ONLY_RE, re.IGNORECASE)

#: ``Abt``/``about``/``ca.`` prefixed dates, which carry no four-digit year but
#: are still dates (``Abt 1801``).
_APPROXIMATE_RE = re.compile(r"(?i)^(?:abt|about|ca|circa)\b")

#: The fewest named rows a document must yield before its grammar is trusted.
_MIN_NAME_ROWS = 5

#: The fewest rows a flat table must show before its column header is trusted.
_MIN_DATA_ROWS = 5

#: How far a header label's start may snap to a data gutter.
_MAX_SNAP = 8

#: The share of probe rows that must have a space at a candidate column before
#: it is treated as a real gutler.
_SNAP_TOLERANCE = 0.95

#: How many rows the geometry probe reads (bounds the O(rows) pass).
_GEOMETRY_PROBE_ROWS = 600

#: Words that begin a line but never a person, used only to keep a prose line
#: inside an arrival section from becoming a continuation row.
_NON_NAME_TOKENS = frozenset(
    {
        "a",
        "an",
        "and",
        "alberta",
        "arrival",
        "arrivals",
        "arrive",
        "arriving",
        "canada",
        "copyright",
        "date",
        "depart",
        "departure",
        "destination",
        "edited",
        "extracted",
        "for",
        "from",
        "germans",
        "in",
        "key",
        "name",
        "of",
        "page",
        "published",
        "reel",
        "researched",
        "ship",
        "ships",
        "surname",
        "the",
        "through",
        "to",
        "transcribed",
    }
)


class GsLayout(str, Enum):
    """The Gedlist and Ship & Immigration layouts this module reads."""

    GEDLIST = "GEDLIST"
    SHIP_TABLE = "SHIP-TABLE"
    SHIP_ARRIVAL = "SHIP-ARRIVAL"
    SHIP_NAME_LIST = "SHIP-NAME-LIST"


class GsRefusal(Exception):
    """A document-deterministic refusal, mirroring ``ParsingRefusal``."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# ---------------------------------------------------------------------------
# The person row model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GsPerson:
    """One identity a row states, with the data the same row states for it.

    Dates and places are kept verbatim from the row.  ``None`` means "the
    parser did not read it", never that the source was blank.  ``sex`` is the
    row's own statement (``M``/``F``) when the document prints a Sex column;
    a name never implies a sex (D-14).
    """

    name: str
    sex: str | None = None
    birth_date: str | None = None
    birth_place: str | None = None
    death_date: str | None = None
    death_place: str | None = None


@dataclass(frozen=True)
class GsRecord:
    """One row as the layout states it: its own person and provenance.

    ``kind`` names the event the row states about that person: ``"birth"``
    (a birth date and/or place), ``"death"`` (a death date and/or place), or
    ``"person"`` (the document names them and states no vital event this
    module reads).  ``raw_line`` is the row's own verbatim source line, the
    record's honest evidence granularity.  ``notes`` holds name-free codes.
    """

    row_index: int
    raw_line: str
    kind: str
    person: GsPerson
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class GsDetection:
    """A content-sniffed answer: the layout, where its header sits, why not."""

    layout: GsLayout | None
    header_line_index: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class GsDocument:
    """A parsed document: its layout, records and cache-relevant provenance."""

    layout: GsLayout | None
    parser_version: str = PARSER_VERSION
    records: tuple[GsRecord, ...] = ()
    refusal_reason: str | None = None
    header_line_index: int | None = None
    document_url: str = ""
    notes: tuple[str, ...] = ()

    @property
    def named_person_count(self) -> int:
        """How many person mentions the document states (not distinct people)."""
        return sum(1 for record in self.records if record.person.name)

    @property
    def person_fact_count(self) -> int:
        """How many records state a vital event about their own person."""
        return sum(1 for record in self.records if record.kind != "person")


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _clean_cell(cell: str | None) -> str:
    """A cell with runs of whitespace collapsed and the ends trimmed."""
    return " ".join((cell or "").split())


def _is_placeholder(cell: str | None) -> bool:
    """Is this cell the transcriber's unreadable-page placeholder?"""
    return _clean_cell(cell).casefold() in _PLACEHOLDER_CELLS


def _year_text(value: str | None) -> str | None:
    """The four-digit year a stated cell carries, verbatim, or ``None``."""
    if not value:
        return None
    match = _YEAR_RE.search(value)
    return match.group(1) if match else None


def _looks_like_a_date(value: str | None) -> bool:
    """Does this GEDLIST sigil value state a date rather than a place?"""
    cell = _clean_cell(value)
    if not cell:
        return False
    return bool(
        _YEAR_RE.search(cell)
        or _MONTH_RE.search(cell)
        or _APPROXIMATE_RE.match(cell)
    )


def _looks_like_a_person(name: str | None) -> bool:
    """Is this a name this module Siedkamp emit?

    Reuses ``extraction._looks_like_name`` -- capitalised start, no digits, a
    bounded word count -- on the whitespace-collapsed name, then requires a
    letter.  Nothing is repaired.  Only the ship grammars use this: GEDLIST
    rows are emitted verbatim per INV-02, because the corpus's truncated
    Gedlist names (``verheiratet,``, ``Zacharias, _____``) are real rows whose
    identity a human merges, not rows to drop.
    """
    from .extraction import _looks_like_name

    cell = _clean_cell(name)
    if not cell or _is_placeholder(cell):
        return False
    if not any(ch.isalpha() for ch in cell):
        return False
    return _looks_like_name(cell)


def _name_has_a_letter(value: str | None) -> bool:
    """Does a GEDLIST row's name cell carry at least one letter?"""
    return bool(value) and any(ch.isalpha() for ch in value)


def _split_name(name: str) -> tuple[str, str]:
    """Split a verbatim name through extraction's helper."""
    from .extraction import split_full_name

    return split_full_name(name)


def _identity_of(name: str):
    """The INV-02 identity key of a verbatim name, or ``None`` when unusable."""
    given, surname = _split_name(name)
    if not given or not surname:
        return None
    return _identity(given, surname)


_variant_table_cache = None


def _identity(given: str, surname: str):
    """The INV-02 identity key, through the process-wide variant table.

    Mirrors ``non_bessarabian._identity`` and ``registers._variants``: the
    table is read once per process, and matching never uses edit distance.
    """
    global _variant_table_cache
    if _variant_table_cache is None:
        from .normalization import load_variant_table

        _variant_table_cache = load_variant_table()
    from .normalization import person_identity_key

    return person_identity_key(given, surname, _variant_table_cache)


def _header_tokens(line: str) -> list[tuple[int, str]]:
    """A header line's ``(start, label)`` tokens, split on 2+ spaces.

    Delegates to the register parsers' one home for header tokenisation so the
    column vocabulary cannot drift between the families.
    """
    from .registers import _header_tokens as register_header_tokens

    return register_header_tokens(line)


def _labels(line: str) -> list[str]:
    """A header line's label strings."""
    return [label for _, label in _header_tokens(line)]


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def _title_line(lines: Sequence[str]) -> str | None:
    """The document's first non-blank line (its own title)."""
    for line in lines[:_SHIP_TITLE_SCAN]:
        if line.strip():
            return line.strip()
    return None


def _gedlist_legend_index(lines: Sequence[str]) -> int | None:
    """Where the GEDLIST legend sits, scanned deep enough for the real corpus."""
    for index, line in enumerate(lines[:_GEDLIST_LEGEND_SCAN]):
        if all(signature in line for signature in _GEDLIST_LEGEND):
            return index
    return None


def _candidate_rows(
    lines: Sequence[str], start: int
) -> list[tuple[int, str]]:
    """The row-shaped lines after ``start``: non-blank, not a rule.

    Each entry keeps its document line index so a record's provenance points
    at the line a reviewer can find, not at a filtered-list position.
    """
    rows: list[tuple[int, str]] = []
    for index, raw in enumerate(lines[start:], start=start):
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        if _RULE_RE.match(stripped):
            continue
        rows.append((index, line))
    return rows


def _column_quality(rows: Sequence[str], cut: int) -> float:
    """The share of rows with a space immediately before column ``cut``."""
    if cut <= 0:
        return 1.0
    if not rows:
        return 0.0
    readable = sum(1 for row in rows if cut > len(row) or row[cut - 1] == " ")
    return readable / len(rows)


def _snap_column(start: int, rows: Sequence[str]) -> int | None:
    """The nearest column with a real data gutter, or ``None``.

    A header label's start is often a character or two off the data gutter
    (``Name`` over a value that begins two columns left, a right-aligned
    numeric column).  Snapping to the closest column that at least
    :data:`_SNAP_TOLERANCE` of the probe rows leave blank is what makes the
    label's band trustworthy; a label with no such column nearby is unusable.
    """
    for offset in range(0, _MAX_SNAP + 1):
        candidates = [start] if offset == 0 else [start - offset, start + offset]
        for cut in candidates:
            if cut < 0:
                continue
            if _column_quality(rows, cut) >= _SNAP_TOLERANCE:
                return cut
    return None


def _header_geometry(
    header: str, rows: Sequence[str]
) -> tuple[list[int | None], list[str]] | None:
    """A flat table's column cuts and labels, or ``None``.

    ``cuts[i]`` is where label ``i``'s band starts; a ``None`` cut means the
    label has no establishable column and every band from it onward is
    unreadable.  The first label must start at column 0 (the name column is
    leftmost in every document here).
    """
    tokens = _header_tokens(header)
    if len(tokens) < 2 or tokens[0][0] != 0:
        return None
    probe = list(rows[:_GEOMETRY_PROBE_ROWS])
    if len(probe) < _MIN_DATA_ROWS:
        return None
    cuts: list[int | None] = [0]
    for start, _label in tokens[1:]:
        cuts.append(_snap_column(start, probe))
    known = [cut for cut in cuts if cut is not None]
    if any(left >= right for left, right in zip(known, known[1:])):
        # Snapping made the bands non-monotonic: the header's own order and the
        # data's columns disagree, so no band can be trusted.
        return None
    return cuts, [label for _, label in tokens]


def _band(
    row: str, cuts: Sequence[int | None], index: int
) -> str | None:
    """One row's cell for band ``index``, or ``None`` when unmappable.

    A band whose end is unknown (the next label could not be snapped) is
    unmappable: its width is a guess, and a guessed width is a misread cell.
    """
    if index < 0 or index >= len(cuts):
        return None
    start = cuts[index]
    if start is None:
        return None
    if index + 1 >= len(cuts):
        end = len(row)
    else:
        end = cuts[index + 1]
        if end is None:
            return None
    if start >= len(row):
        return ""
    return row[start:end].strip()


def _band_is_complete(row: str, cuts: Sequence[int | None], index: int) -> bool:
    """Does this row end band ``index`` cleanly (a space or end of line)?

    A row whose name overruns its band has shifted every following cell; such
    a row is skipped rather than read with somebody else's age or date.
    """
    if index < 0 or index >= len(cuts) or index + 1 >= len(cuts):
        return True
    end = cuts[index + 1]
    if end is None:
        return False
    return end > len(row) or row[end - 1] == " "


def _name_band_indices(labels: Sequence[str]) -> tuple[int, ...]:
    """The person-name bands: the first name label plus contiguous name labels.

    The first name-labelled column is the person's name.  A band immediately
    after it that is *also* name-labelled is the other half of a split name
    (``Last Name`` + ``First Name``).  A later ``Name`` column is somebody or
    something else -- the Mennonite index's ``Ship Name`` -- and is never
    joined to the person.
    """
    first = None
    for index, label in enumerate(labels):
        if label.strip().lower() in _NAME_LABELS:
            first = index
            break
    if first is None:
        return ()
    bands = [first]
    index = first + 1
    while index < len(labels) and labels[index].strip().lower() in _NAME_LABELS:
        bands.append(index)
        index += 1
    return tuple(bands)


def _find_table_header(
    lines: Sequence[str], *, require_ship_label: bool
) -> int | None:
    """The first flat-table header with an establishable name column."""
    for index, line in enumerate(lines[:_SHIP_HEADER_SCAN]):
        stripped = line.strip()
        if not stripped or _RULE_RE.match(stripped):
            continue
        labels = _labels(line)
        lows = [label.lower() for label in labels]
        if not any(low in _NAME_LABELS for low in lows):
            continue
        if require_ship_label and not any(
            _SHIP_LABEL_RE.search(low) for low in lows
        ):
            continue
        rows = _candidate_rows(lines, index + 1)
        if len(rows) < _MIN_DATA_ROWS:
            continue
        if _header_geometry(line, rows) is None:
            continue
        if not _name_band_indices(labels):
            continue
        return index
    return None


def _find_arrival_header(lines: Sequence[str]) -> int | None:
    """The first per-section ``Name ... Age ...`` header of an arrival list."""
    for index, line in enumerate(lines[:_SHIP_ARRIVAL_HEADER_SCAN]):
        stripped = line.strip()
        if not stripped or _RULE_RE.match(stripped):
            continue
        lows = [label.lower() for label in _labels(line)]
        if not lows:
            continue
        if any(low in _NAME_LABELS for low in lows) and any(
            "age" in low for low in lows
        ):
            return index
    return None


def _composed_name(line: str) -> str | None:
    """A heading/frame-grouped bare list line as a ``Surname, Given`` name.

    The line must be *only* a name: one to four capitalised family-name words,
    a comma, and one to six given-name words, with no digits anywhere.  That
    is what keeps the frame lists' prose (a sentence with a comma and a year,
    a compiler's address) out of the person set.
    """
    stripped = _clean_cell(line)
    if not stripped or "," not in stripped:
        return None
    surname, _, given = stripped.partition(",")
    surname = surname.strip()
    given = given.strip()
    if not surname or not given:
        return None
    if any(ch.isdigit() for ch in stripped):
        return None
    family_words = surname.split()
    given_words = given.split()
    if not 1 <= len(family_words) <= 4 or not 1 <= len(given_words) <= 6:
        return None
    for word in family_words + given_words:
        if not (word[0].isupper() or word[0] in "('-\""):
            return None
    return f"{surname}, {given}"


def _first_frame_line(lines: Sequence[str]) -> int | None:
    """Where the frame-grouped list begins, or ``None`` when it never does."""
    for index, line in enumerate(lines[:4000]):
        if _FRAME_LINE_RE.match(line):
            return index
    return None


def _is_name_list(lines: Sequence[str]) -> bool:
    """Does the document hold a heading/frame-grouped bare name list?

    A frame heading is required, and only names *after* it count: the real
    document's front matter is prose, and a compiler's address
    (``Bethlehem, Pa.``) is a comma form a naive predicate would read as a
    person.
    """
    start = _first_frame_line(lines)
    if start is None:
        return False
    found = 0
    for line in lines[start:4000]:
        if _composed_name(line) is not None:
            found += 1
            if found >= _MIN_NAME_ROWS:
                return True
    return False


def detect_gedlist_ship_layout(text: str | None) -> GsDetection:
    """Classify a Gedlist or Ship & Immigration document from its content.

    Content only: the URL never selects a layout.

    * the GEDLIST legend anywhere in the first
      :data:`_GEDLIST_LEGEND_SCAN` lines -> ``GEDLIST``;
    * a ship/emigration title marker plus per-ship sections and a
      ``Name ... Age`` header -> ``SHIP-ARRIVAL``;
    * a flat header with an establishable name column (and, when the title is
      not marked, a ship-specific label) -> ``SHIP-TABLE``;
    * a marked document whose rows are a heading/frame-grouped comma-name list
      -> ``SHIP-NAME-LIST``;
    * no text -> ``empty-document``; anything else -> ``ship-layout-unreadable``.
    """
    if text is None or not text.strip():
        return GsDetection(layout=None, reason=REFUSAL_EMPTY)

    lines = text.splitlines()

    legend_index = _gedlist_legend_index(lines)
    if legend_index is not None:
        return GsDetection(
            layout=GsLayout.GEDLIST, header_line_index=legend_index
        )

    title = _title_line(lines)
    title_marked = bool(title and _TITLE_MARKER_RE.search(title))

    if title_marked:
        arrival_header = _find_arrival_header(lines)
        if arrival_header is not None and any(
            _SECTION_RE.match(line)
            for line in lines[:_SHIP_ARRIVAL_HEADER_SCAN]
        ):
            return GsDetection(
                layout=GsLayout.SHIP_ARRIVAL,
                header_line_index=arrival_header,
            )

    table_header = _find_table_header(
        lines, require_ship_label=not title_marked
    )
    if table_header is not None:
        return GsDetection(
            layout=GsLayout.SHIP_TABLE, header_line_index=table_header
        )

    if title_marked and _is_name_list(lines):
        return GsDetection(layout=GsLayout.SHIP_NAME_LIST, header_line_index=0)

    return GsDetection(layout=None, reason=REFUSAL_SHIP_LAYOUT)


def is_gedlist_ship_document(text: str | None) -> bool:
    """Does this document belong to one of the layouts read here?"""
    return detect_gedlist_ship_layout(text).layout is not None


# ---------------------------------------------------------------------------
# GEDLIST: the sigil-delimited person list
# ---------------------------------------------------------------------------


def _gedlist_value_is_a_note(value: str | None) -> bool:
    """Is this sigil value a note (``INFANT``, ``child``) rather than data?"""
    return _clean_cell(value).casefold().strip(".,") in _GEDLIST_NOTE_CELLS


def _gedlist_date_and_place(
    values: Sequence[str],
) -> tuple[str | None, str | None]:
    """One sigil's ``(date, place)`` from its verbatim values.

    GEDCOM order is DATE then PLAC, so two values are read in order.  A single
    value is classified by what it states: a value carrying no year, month or
    ``Abt`` cannot be a date, so it is the place (``* Nebraska`` is a birth
    place, not a birth date).  A note-shaped cell (``INFANT``, ``child``) is
    read as absent in either slot.  Absence stays ``None``.
    """
    if not values:
        return None, None
    if len(values) >= 2:
        date, place = values[0], values[1]
    else:
        value = values[0]
        if _looks_like_a_date(value):
            date, place = value, None
        else:
            date, place = None, value
    if _gedlist_value_is_a_note(date):
        date = None
    if _gedlist_value_is_a_note(place):
        place = None
    return date, place


def parse_gedlist_records(text: str) -> tuple[GsRecord, ...]:
    """Read one GEDLIST sigil list into per-person records.

    Fail closed.  A row whose first cell is not a name (empty, no letter, or
    starting with a sigil) or that carries more than two values under one
    sigil refuses the whole document with ``gedlist-sigils-unreliable``: a
    half-read row is never trusted, and the family's contract is
    all-or-nothing.

    Three real-corpus shapes the shallower M054 parser refused are read here:

    * a literal ``*``/``+`` inside a name or a value (``Georg* Friedrich``,
      ``1876*``) -- a footnote marker, not a delimiter, because a delimiter has
      whitespace on both sides;
    * a trailing sigil with no value (``Butler, William *``) -- the source
      states "born" and leaves the cell blank, so the field is absent;
    * a prose preface before the legend (the church-book compilations) -- the
      legend is searched 400 lines in, not 20.

    ``c``/``b`` values are cut at their marker and never absorbed into a
    birth/death place; the record carries the name-free note
    ``gedlist-unread-sigil``.
    """
    detection = detect_gedlist_ship_layout(text)
    if (
        detection.layout is not GsLayout.GEDLIST
        or detection.header_line_index is None
    ):
        raise GsRefusal(REFUSAL_GEDLIST_LAYOUT)

    lines = text.splitlines()
    records: list[GsRecord] = []
    for row_index, raw in enumerate(
        lines[detection.header_line_index + 1:],
        start=detection.header_line_index + 1,
    ):
        line = raw.rstrip()
        if not line.strip():
            continue
        if all(signature in line for signature in _GEDLIST_LEGEND):
            # A repeated legend (a second section) is not a person.
            continue
        if not _name_has_a_letter(line):
            # A control-character line (the DOS EOF marker) states nobody.
            continue

        segments = _GEDLIST_SIGIL_RE.split(line)
        if len(segments) % 2 == 0:
            raise GsRefusal(REFUSAL_GEDLIST_SIGILS)
        name = segments[0].strip()
        if not _name_has_a_letter(name) or name[:1] in ("*", "+"):
            # A row whose first cell is a sigil has no name: the splitter had
            # to start inside a delimiter and the row is malformed.
            raise GsRefusal(REFUSAL_GEDLIST_SIGILS)

        notes: list[str] = []
        birth_values: list[str] = []
        death_values: list[str] = []
        for sigil, value in zip(segments[1::2], segments[2::2]):
            value = value.strip()
            marker = _GEDLIST_UNREAD_MARKER_RE.search(value)
            if marker:
                # c = christened, b = buried: on the document's own legend but
                # with no field in the record model.  Cut here so the unread
                # event never pollutes the birth/death place.
                notes.append(NOTE_UNREAD_SIGIL)
                value = value[: marker.start()].strip()
            if not value:
                continue
            (birth_values if sigil == "*" else death_values).append(value)

        if len(birth_values) > 2 or len(death_values) > 2:
            raise GsRefusal(REFUSAL_GEDLIST_SIGILS)

        birth_date, birth_place = _gedlist_date_and_place(birth_values)
        death_date, death_place = _gedlist_date_and_place(death_values)
        if birth_date or birth_place:
            kind = "birth"
        elif death_date or death_place:
            kind = "death"
        else:
            kind = "person"

        records.append(
            GsRecord(
                row_index=row_index,
                raw_line=line,
                kind=kind,
                person=GsPerson(
                    name=name,
                    birth_date=birth_date,
                    birth_place=birth_place,
                    death_date=death_date,
                    death_place=death_place,
                ),
                notes=tuple(dict.fromkeys(notes)),
            )
        )

    if len(records) < _MIN_NAME_ROWS:
        raise GsRefusal(REFUSAL_GEDLIST_LAYOUT)
    return tuple(records)


# ---------------------------------------------------------------------------
# SHIP-TABLE: the flag-emigration and passenger indexes
# ---------------------------------------------------------------------------


def _header_says_estimated(lines: Sequence[str], header_index: int) -> bool:
    """Does the header (or the line above it) qualify the birth date as estimated?"""
    for index in (header_index, header_index - 1):
        if index < 0 or index >= len(lines):
            continue
        if "estimated" in lines[index].lower():
            return True
    return False


def _label_names_a_family(label: str) -> bool:
    """Does this column label name the family-name half of a split name?"""
    low = label.strip().lower()
    return any(word in low for word in ("last", "surname", "family"))


def _label_names_a_given_name(label: str) -> bool:
    """Does this column label name the given-name half of a split name?"""
    low = label.strip().lower()
    return any(word in low for word in ("first", "given"))


def _join_split_name(
    parts: Sequence[str],
    labels: Sequence[str] | None = None,
) -> tuple[str, str | None]:
    """Join a document's split name bands as ``Family, Given``.

    Returns ``(name, family_token)``.  ``family_token`` is set only when the
    order had to be read from the data (a single band printing both parts), so
    the caller can validate that order across the document before trusting it.

    With two or more name bands the order comes from the document's own
    *labels* -- a ``Last Name``/``First Name`` pair and a
    ``First Name``/``Last Name`` pair both read as ``Family, Given``, which is
    the one form every downstream identity helper reads.  Nothing is compared
    by name shape: the labels state which band is which.
    """
    cleaned = [_clean_cell(part) for part in parts if _clean_cell(part)]
    if not cleaned:
        return "", None
    if len(cleaned) > 1:
        band_labels = list(labels or ())
        if len(band_labels) == len(parts):
            family_like = [
                _clean_cell(part)
                for part, label in zip(parts, band_labels)
                if _clean_cell(part) and _label_names_a_family(label)
            ]
            given_like = [
                _clean_cell(part)
                for part, label in zip(parts, band_labels)
                if _clean_cell(part) and _label_names_a_given_name(label)
            ]
            if family_like and given_like and (
                len(family_like) + len(given_like) == len(cleaned)
            ):
                return ", ".join(family_like + given_like), None
        # Unclassifiable labels: keep the document's own band order.
        return ", ".join(cleaned), None
    value = cleaned[0]
    if "," in value:
        return value, None
    chunks = [chunk for chunk in re.split(r"\s{2,}", parts[0].strip()) if chunk.strip()]
    if len(chunks) >= 2:
        family = _clean_cell(chunks[0])
        given = " ".join(_clean_cell(chunk) for chunk in chunks[1:])
        if family and given:
            return f"{family}, {given}", family
    return value, None


def _family_order_is_proven(families: Sequence[str]) -> bool:
    """Is the first name token the document's sort key?

    A passenger master list is alphabetised by its family-name column.  If the
    first token of the name band is non-decreasing across the document, the
    document itself proves that token is the sort key -- and therefore the
    family name -- without ever comparing two names for similarity.  A
    document where it is not sorted refuses ``ship-names-unseparated`` rather
    than guess the order.
    """
    comparable = [family.casefold() for family in families if family]
    if len(comparable) < 10:
        return False
    descents = sum(
        1
        for left, right in zip(comparable, comparable[1:])
        if left > right
    )
    return descents * 10 <= len(comparable)


def _is_repeated_header(line: str, labels: Sequence[str]) -> bool:
    """Does this line restate the table's own header?"""
    stripped = line.strip()
    if not stripped:
        return False
    normalised = " ".join(stripped.split())
    candidates = [
        " ".join(label.split()) for label in labels if len(label.strip()) > 1
    ]
    shared = [label for label in candidates if label in normalised]
    return len(shared) >= max(2, len(candidates) // 2)


def parse_ship_table_records(
    text: str, header_index: int | None = None
) -> tuple[GsRecord, ...]:
    """Read one flat ship/emigration person index.

    Only the person's name and, when the document prints a correctly labelled
    column for it, a stated birth date and sex are read.  An emigration year, an
    arrival date, an age, a port, a village and a destination are *not* vital
    events about the person and stay in the row evidence -- in particular a
    declared ``YEAR`` column in an emigration index is the year the family
    left, never a birth year.
    """
    detection = detect_gedlist_ship_layout(text)
    if detection.layout is not GsLayout.SHIP_TABLE:
        raise GsRefusal(REFUSAL_SHIP_LAYOUT)
    if header_index is None:
        header_index = detection.header_line_index
    if header_index is None:
        raise GsRefusal(REFUSAL_SHIP_LAYOUT)

    lines = text.splitlines()
    header = lines[header_index]
    body = _candidate_rows(lines, header_index + 1)
    rows = [line for _index, line in body]
    geometry = _header_geometry(header, rows)
    if geometry is None:
        raise GsRefusal(REFUSAL_SHIP_COLUMNS)
    cuts, labels = geometry

    name_bands = _name_band_indices(labels)
    if not name_bands:
        raise GsRefusal(REFUSAL_SHIP_COLUMNS)

    birth_index = None
    sex_index = None
    for index, label in enumerate(labels):
        if index in name_bands:
            continue
        low = label.strip().lower()
        if birth_index is None and low in _BIRTH_LABELS:
            birth_index = index
        if sex_index is None and low == _SEX_LABEL:
            sex_index = index

    estimated = birth_index is not None and _header_says_estimated(
        lines, header_index
    )

    # First pass: read the name cells and the family tokens the split shape
    # exposes, so the document can prove its own name order before any record
    # is built.
    staged: list[tuple[int, str, str, str | None]] = []
    families: list[str] = []
    for row_index, raw in body:
        if _is_repeated_header(raw, labels):
            continue
        parts: list[str] = []
        complete = True
        for band_index in name_bands:
            value = _band(raw, cuts, band_index)
            if value is None:
                complete = False
                break
            parts.append(value)
            if not _band_is_complete(raw, cuts, band_index):
                complete = False
                break
        if not complete or not any(_clean_cell(part) for part in parts):
            continue
        name, family = _join_split_name(
            parts, [labels[band] for band in name_bands]
        )
        if not name or not _looks_like_a_person(name):
            continue
        staged.append((row_index, raw, name, family))
        if family:
            families.append(family)

    if families:
        if not _family_order_is_proven(families):
            raise GsRefusal(REFUSAL_SHIP_NAMES)
    if len(staged) < _MIN_NAME_ROWS:
        raise GsRefusal(REFUSAL_SHIP_COLUMNS)

    records: list[GsRecord] = []
    for row_index, raw, name, family in staged:
        birth = _band(raw, cuts, birth_index) if birth_index is not None else None
        if birth is not None:
            birth = _clean_cell(birth)
            if not birth or _is_placeholder(birth) or not _looks_like_a_date(birth):
                birth = None
        sex = _band(raw, cuts, sex_index) if sex_index is not None else None
        if sex is not None:
            token = _clean_cell(sex).lower().rstrip(".")
            sex = token.upper() if token in ("m", "f") else None
        notes: list[str] = []
        if birth and estimated:
            # The header qualifies the whole birth column as estimated; the
            # note travels with each record that carries one.
            notes.append(NOTE_ESTIMATED_BIRTH)
        if family:
            # This record's name was joined from a document that proves its
            # family-name-first band order across the whole table.
            notes.append(NOTE_FAMILY_NAME_FIRST)
        if birth:
            kind = "birth"
        else:
            kind = "person"
        records.append(
            GsRecord(
                row_index=row_index,
                raw_line=raw,
                kind=kind,
                person=GsPerson(
                    name=name,
                    sex=sex,
                    birth_date=birth,
                ),
                notes=tuple(notes),
            )
        )
    return tuple(records)


# ---------------------------------------------------------------------------
# SHIP-ARRIVAL: the sectioned passenger lists
# ---------------------------------------------------------------------------


def _arrival_header_has_sex(line: str) -> bool:
    """Does this per-section header print a Sex column?

    The real header can fuse several labels into one token
    (``Age Sex Pg-Lin Calling``), so the check is a substring of the label, not
    an exact token.  The value is only read when the cell right after the age
    is ``m``/``f``, so a fused header cannot invent a sex from another cell.
    """
    return any("sex" in label.strip().lower() for label in _labels(line))


def _arrival_row_fields(line: str) -> list[str]:
    """The row's cells, split on runs of 2+ spaces."""
    return [cell for cell in re.split(r"\s{2,}", line.strip()) if cell.strip()]


def parse_ship_arrival_records(
    text: str, header_index: int | None = None
) -> tuple[GsRecord, ...]:
    """Read one sectioned ship arrival list.

    Each per-ship section is introduced by its own ``Name ... Age ...`` header.
    A row whose name cell prints only a given name is the previous family
    group's continuation and inherits the group's surname; a row that starts a
    new group prints the family name first (the document's own band order, and
    the only order a continuation row makes sense under).  Age is not a birth
    date and is never emitted; only the person's name and a stated Sex are.
    """
    detection = detect_gedlist_ship_layout(text)
    if detection.layout is not GsLayout.SHIP_ARRIVAL:
        raise GsRefusal(REFUSAL_SHIP_LAYOUT)
    if header_index is None:
        header_index = detection.header_line_index
    if header_index is None:
        raise GsRefusal(REFUSAL_SHIP_LAYOUT)

    lines = text.splitlines()
    has_sex = _arrival_header_has_sex(lines[header_index])

    records: list[GsRecord] = []
    in_section = False
    current_family: str | None = None
    seen_header = False

    # Scan from the document start: the first section's rows sit *after* the
    # detected header but their ``SHIP:`` marker sits before it, and starting
    # at the header would make every row of the first ship look headerless.
    for row_index, raw in enumerate(lines):
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            continue
        if _SECTION_RE.match(line):
            in_section = True
            current_family = None
            seen_header = False
            continue
        if _RULE_RE.match(stripped):
            continue
        lows = [label.lower() for label in _labels(line)]
        if any(low in _NAME_LABELS for low in lows) and any(
            "age" in low for low in lows
        ):
            # The next ship's (or the same ship's) column header.
            seen_header = True
            current_family = None
            has_sex = _arrival_header_has_sex(line)
            continue
        if not in_section or not seen_header:
            continue

        fields = _arrival_row_fields(line)
        if len(fields) < 2:
            continue
        age_at = None
        for index, field in enumerate(fields):
            if index >= 1 and _AGE_RE.match(field.strip()):
                age_at = index
                break
        if age_at is None:
            continue

        name_fields = fields[:age_at]
        if not name_fields:
            continue
        joined = _clean_cell(" ".join(name_fields))
        if "," in joined:
            name = joined
            given = joined.partition(",")[2].strip()
            family = joined.partition(",")[0].strip()
        elif len(name_fields) == 1:
            given = _clean_cell(name_fields[0])
            if current_family is None:
                # A given name with no family group to belong to is not a
                # person this parser can name.
                continue
            name = f"{current_family}, {given}"
            family = current_family
        else:
            family = _clean_cell(name_fields[0])
            given = " ".join(_clean_cell(cell) for cell in name_fields[1:])
            if not family or not given:
                continue
            name = f"{family}, {given}"

        if not given or not family:
            continue
        if (
            family.casefold() in _NON_NAME_TOKENS
            or given.casefold() in _NON_NAME_TOKENS
        ):
            # A prose line inside a section that happens to print a number
            # where the age column is (``page  12  of the register``) is not a
            # passenger.
            continue
        if not _looks_like_a_person(name):
            continue
        current_family = family

        sex = None
        if has_sex and age_at + 1 < len(fields):
            token = _clean_cell(fields[age_at + 1]).lower().rstrip(".")
            if token in ("m", "f"):
                sex = token.upper()

        records.append(
            GsRecord(
                row_index=row_index,
                raw_line=line,
                kind="person",
                person=GsPerson(name=name, sex=sex),
            )
        )

    if len(records) < _MIN_NAME_ROWS:
        raise GsRefusal(REFUSAL_SHIP_SECTIONS)
    return tuple(records)


# ---------------------------------------------------------------------------
# SHIP-NAME-LIST: the frame-grouped bare name lists
# ---------------------------------------------------------------------------


def parse_ship_name_list_records(
    text: str, header_index: int | None = None
) -> tuple[GsRecord, ...]:
    """Read one heading/frame-grouped bare ``Surname, Given`` list.

    The rows state a name and nothing else, so the records are name mentions:
    no date, no place, no relationship.
    """
    detection = detect_gedlist_ship_layout(text)
    if detection.layout is not GsLayout.SHIP_NAME_LIST:
        raise GsRefusal(REFUSAL_SHIP_LAYOUT)

    lines = text.splitlines()
    start = _first_frame_line(lines)
    if start is None:
        raise GsRefusal(REFUSAL_SHIP_COLUMNS)

    records: list[GsRecord] = []
    for row_index, raw in enumerate(lines):
        if row_index < start:
            continue
        line = raw.rstrip()
        name = _composed_name(line)
        if name is None:
            continue
        records.append(
            GsRecord(
                row_index=row_index,
                raw_line=line,
                kind="person",
                person=GsPerson(name=name),
            )
        )
    if len(records) < _MIN_NAME_ROWS:
        raise GsRefusal(REFUSAL_SHIP_COLUMNS)
    return tuple(records)


# ---------------------------------------------------------------------------
# Document-level parse
# ---------------------------------------------------------------------------


def _layout_parser(layout: GsLayout, header_index: int | None):
    """The parser callable for one layout, bound to its header position."""
    if layout is GsLayout.GEDLIST:
        return lambda text: parse_gedlist_records(text)
    if layout is GsLayout.SHIP_TABLE:
        return lambda text: parse_ship_table_records(text, header_index)
    if layout is GsLayout.SHIP_ARRIVAL:
        return lambda text: parse_ship_arrival_records(text, header_index)
    return lambda text: parse_ship_name_list_records(text, header_index)


def parse_gedlist_ship_document(
    text: str | None, url: str = ""
) -> GsDocument:
    """Detect and parse one Gedlist or Ship & Immigration document.

    ``url`` is provenance only; it never selects a layout.  Every failure path
    returns an empty record set with a named refusal:

    * detection's own reasons (``empty-document``, ``ship-layout-unreadable``);
    * the layout parser's reasons (``gedlist-sigils-unreliable``,
      ``gedlist-layout-unreadable``, ``ship-columns-unreliable``,
      ``ship-names-unseparated``, ``ship-sections-unreliable``);
    * a parser that raises anything else is ``parser-error`` and contributes
      no records -- a half-emitted record set is never trusted.
    """
    detection = detect_gedlist_ship_layout(text)
    if detection.layout is None:
        return GsDocument(
            layout=None,
            records=(),
            refusal_reason=detection.reason or REFUSAL_SHIP_LAYOUT,
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    parser = _layout_parser(detection.layout, detection.header_line_index)
    try:
        records = tuple(parser(text or ""))
    except GsRefusal as exc:
        logger.debug(
            "gedlist/ship parser refused: layout=%s url=%s reason=%s",
            detection.layout.value,
            url,
            exc.reason,
        )
        return GsDocument(
            layout=detection.layout,
            records=(),
            refusal_reason=exc.reason,
            header_line_index=detection.header_line_index,
            document_url=url,
        )
    except Exception as exc:  # fail closed: a broken parser is a refusal
        logger.warning(
            "gedlist/ship parser failed: layout=%s url=%s error=%s",
            detection.layout.value,
            url,
            type(exc).__name__,
        )
        return GsDocument(
            layout=detection.layout,
            records=(),
            refusal_reason="parser-error",
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    notes = tuple(
        dict.fromkeys(
            note for record in records for note in record.notes
        )
    )
    logger.debug(
        "gedlist/ship parsed: layout=%s url=%s records=%d",
        detection.layout.value,
        url,
        len(records),
    )
    return GsDocument(
        layout=detection.layout,
        records=records,
        refusal_reason=None,
        header_line_index=detection.header_line_index,
        document_url=url,
        notes=notes,
    )


def records_as_parsed(document: GsDocument):
    """The document's records in the format-neutral ``ParsedRecord`` shape.

    Only person fields are set, so the registry's generic projection can never
    turn one of these rows into a relationship edge.  ``kind`` is preserved so
    a caller can distinguish a stated birth from a bare name mention.
    """
    from .non_bessarabian import ParsedRecord

    records: list[ParsedRecord] = []
    for record in document.records:
        records.append(
            ParsedRecord(
                row_index=record.row_index,
                raw_line=record.raw_line,
                role="person",
                kind=record.kind,
                name=record.person.name,
                sex=record.person.sex,
                birth_date=record.person.birth_date,
                birth_place=record.person.birth_place,
                death_date=record.person.death_date,
                death_place=record.person.death_place,
            )
        )
    return tuple(records)


# ---------------------------------------------------------------------------
# Subject-relative projection
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GsResult:
    """The subject-relative projection of one parsed document.

    ``person_facts`` are facts about the crawl subject (INV-01: a record that
    names somebody else is that person's statement, and their own visit Siedkamp
    read it).  There are no candidates and no edges: nothing this module reads
    states a relationship.
    """

    person_facts: tuple = ()
    layout: GsLayout | None = None
    refusal_reason: str | None = None
    record_count: int = 0


def _fact_for(person: GsPerson, record: GsRecord, url: str):
    """The subject-relative ``PersonFact`` one row states about its own person."""
    from .extraction import PersonFact

    return PersonFact(
        raw_name=person.name,
        birth_year=_year_text(person.birth_date),
        birth_place=person.birth_place,
        death_year=_year_text(person.death_date),
        death_place=person.death_place,
        sex=person.sex,
        is_subject=True,
        document_url=url,
        evidence={"name": record.raw_line},
        # A ``+`` death line names only the deceased: a bare death row, the
        # one shape the crawl's death-row attribution guard exists for
        # (M094 review required change 3). A combined birth+death line
        # carries its own birth data (self-identifying) and is not bare.
        bare_death_row=(
            bool(person.death_date or person.death_place)
            and person.birth_date is None
        ),
    )


def project_gedlist_ship_document(
    document: GsDocument,
    subject_given: str,
    subject_surname: str,
) -> GsResult:
    """Project a parsed document into subject-relative person facts.

    INV-01 is exact: only a record whose own name is the crawl subject emits
    anything.  Deduplication is by the fact's own natural key (name, stated
    birth/death year and place, sex), not by name alone: a Gedlist file can
    state two same-named people with different births, and both are honest
    facts for the graph's identity resolution -- INV-02 splits them on the
    stated data, never on a name similarity.
    """
    result = GsResult(
        layout=document.layout,
        refusal_reason=document.refusal_reason,
        record_count=len(document.records),
    )
    if not document.records or document.layout is None:
        return result

    want = _identity(subject_given, subject_surname)
    seen: set[tuple] = set()
    person_facts: list = []
    for record in document.records:
        person = record.person
        if not person.name:
            continue
        if _identity_of(person.name) != want:
            continue
        birth_year = _year_text(person.birth_date)
        death_year = _year_text(person.death_date)
        fact_key = (
            person.name.casefold(),
            birth_year,
            person.birth_place,
            death_year,
            person.death_place,
            person.sex,
        )
        if fact_key in seen:
            continue
        seen.add(fact_key)
        person_facts.append(_fact_for(person, record, document.document_url))
    return GsResult(
        person_facts=tuple(person_facts),
        layout=document.layout,
        refusal_reason=document.refusal_reason,
        record_count=len(document.records),
    )


__all__ = [
    "NOTE_ESTIMATED_BIRTH",
    "NOTE_FAMILY_NAME_FIRST",
    "NOTE_UNREAD_SIGIL",
    "PARSER_VERSION",
    "REFUSAL_EMPTY",
    "REFUSAL_GEDLIST_LAYOUT",
    "REFUSAL_GEDLIST_SIGILS",
    "REFUSAL_SHIP_COLUMNS",
    "REFUSAL_SHIP_LAYOUT",
    "REFUSAL_SHIP_NAMES",
    "REFUSAL_SHIP_SECTIONS",
    "SHIP_FORMAT",
    "GsDetection",
    "GsDocument",
    "GsLayout",
    "GsPerson",
    "GsRecord",
    "GsRefusal",
    "GsResult",
    "detect_gedlist_ship_layout",
    "is_gedlist_ship_document",
    "parse_gedlist_records",
    "parse_gedlist_ship_document",
    "parse_ship_arrival_records",
    "parse_ship_name_list_records",
    "parse_ship_table_records",
    "project_gedlist_ship_document",
    "records_as_parsed",
]
