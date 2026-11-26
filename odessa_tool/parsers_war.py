"""The War Records category's index layouts that have a grammar (M071/S03).

The War Records category is not one format.  ``docs/open_tasks.md`` section 50
measures the category at 139 uncovered person-document records on the planning
corpus, and the survey in ``docs/vital_record_formats.md`` section 1 shows why:
``war/ewz`` is 98 % the EWZ resettlement index (already parsed by
``non_bessarabian._parse_ewz_records``, M054), while the rest of the category is
the Deutsches Auslands-Institut (DAI) film indexes, the Captured German
Documents marriage indexes, the execution lists and the repression lists --
mutually different tables.  This module reads the four layouts that repeat and
have a column grammar, and refuses the rest by name:

* **WAR-MARRIAGE** -- the Captured German Documents marriage index
  (``Husband / A / Spouse / B / C / D / E / Village / Remarks``) and the DAI
  couple index (``Last, First / Spouse / Where From / Place / Film / Frame /
  No / Remarks``).  A row states two people and their marriage; the single
  letters are read through the document's own printed legend
  (``C - Year Married``), never guessed from the letter.
* **WAR-BIRTH** -- the DAI birth / Ahnentafel person index
  (``Last, First Name / D/M / Year / Place / Father / Mother / # / Film /
  Frame / Remarks``).  A row states one person's birth, and its Father/Mother
  cells state a parent-child relationship when (and only when) the cell
  prints a full ``Surname, Given`` name.
* **WAR-EXECUTION** -- the ``Odessa Province Executions 1937 - 1938`` list
  (``Surname, Given / Father / Born / Died / No. / Neues Leben Issue /
  Extractor``).  A row states the executed person's birth year and death.
* **WAR-INDEX** -- the remaining DAI person indexes (Index of Academics, the
  1816 census index, the Ahnentafel index variants) whose row states a person
  and context but no vital event this module reads.  Like the LAND layout
  (M071/S02), such a row yields a name-mention person fact only.

What a record emits
-------------------
Every record carries :attr:`WarRecord.persons` (the identities the row states,
with the data the same row states for them) and :attr:`WarRecord.edges` (the
relationships the row states: ``parent-child`` for a birth row's fully-named
parent, ``marriage`` for a couple row).  That is the parser's whole output:
persons and edges, never a graph mutation.

Relationship edges are **review-gated** (D208).  ``SPOUSE``, ``Sterbhagen`` and
``OTHERH`` are the relationship formats whose edges may not reach the graph
before a human accepts them, and every relationship format this module reads
follows the same rule: :func:`project_war_document` projects a relationship
into :class:`~odessa_tool.candidate_facts.CandidateFact` rows and never into a
graph edge.  A person's own birth/death is not a relationship claim, so a
WAR-BIRTH, WAR-EXECUTION or WAR-INDEX row that names the crawl subject yields
a :class:`~odessa_tool.extraction.PersonFact` -- but only for the layout whose
row *is* about that person.

INV-03 at parse time
--------------------
Every proposed edge runs through the same chronological gates the crawl uses
(:func:`sanity.check_parent_child`, :func:`sanity.check_marriage`,
:func:`sanity.check_spouse_sex`) plus the structural one-identity self-edge
rule, before it is attached to a record:

* a rejected edge is dropped from :attr:`WarRecord.edges` and its reason is
  recorded in :attr:`WarRecord.notes` (a name-free code -- the per-document
  DEBUG line carries counts only);
* every person the row named stays in :attr:`WarRecord.persons`, so a
  reviewer still sees them and the crawl still gets their fact;
* the graph-level topology gate (``PersonGraph.check_structural_integrity``)
  is applied later, when an accepted candidate is folded into the graph by
  ``crawl.apply_accepted_candidates`` -- a parser holds no graph and must not
  invent one to gate against.

What is deliberately not read
------------------------------
* **A parent cell that prints only a given name.**  The executions list's
  ``Father`` column and the 1816 census index's ``father`` column state a
  given name only (the patronymic form).  A given name alone cannot become an
  identity node (INV-02), and inheriting the child's surname would be a
  naming-convention guess.  Such a cell is a name-free note
  (``war-parent-given-name-only``), never a person and never an edge; the
  partially-named-parent work is M071/S05's, behind its own anchor.
* **Ages.**  ``A``/``B`` are ages at marriage and the census's ``age`` is an
  age at the census; neither is a stated birth date, and subtracting from the
  event year would manufacture one.  They stay in the row evidence.
* **The ``C``/``D``/``E`` letters without the legend.**  The marriage index's
  legend is what says ``C`` is the year married; without that printed legend
  the letter says nothing this parser Siedkamp read.
* **Split name columns.**  ``cgd5f`` and ``josefst`` print ``No. / Last /
  First`` (no comma) and ``Family Name / Given`` with blank-name continuation
  rows; the hybrid splitter's row predicate is the comma form, so these refuse
  ``war-columns-unreliable`` rather than risk a misaligned name.  The
  ``cgdklos`` two-line header refuses the same way.
* **Prose and document-level tables.**  ``dai321b`` (translated reports),
  ``repress`` (the repression lists' names sit in a much later free-form
  table), ``dai317d`` (a film table of contents) and the village-index files
  have no row grammar this module can establish; they refuse
  ``war-layout-unreadable``.

Wiring (S06 owns it)
--------------------
Nothing here is wired into detection or the crawl by this module.  The four
pieces, in this order:

1. **Detection claims a War Records document before the registry's generic
   branches.**  A ``WAR-MARRIAGE`` document is also a name+spouse table the
   registry would call ``SPOUSE``, and a ``WAR-BIRTH`` document looks like a
   register with parent columns; :func:`detect_war_layout` is the content-only
   answer that keeps them in the War Records bucket.  Its own war-marker gate
   is what stops it from claiming a Bessarabian register that happens to have
   the same column geometry.

   Detection is **format-based, not directory-based**: the real corpus has a
   DAI person index published under ``ships`` (the Hopf emigration list), and
   the same index grammar claims it as ``WAR-INDEX``.  That claim is honest --
   a name-mention fact, no vital event, no relationship -- but S06 must order
   the *dedicated* parsers first (the EWZ parser in ``non_bessarabian``, and
   S04's ship parser) so a parser with more to say about a document it also
   claims is never preempted by this name-mention index.
2. **Add the bucket to the registry.**  ``DocumentFormat`` (in
   ``non_bessarabian.py``) has no War Records value; add one (the module
   exports ``WAR_FORMAT = "WAR"`` as the candidate ``format`` string) and
   register :func:`parse_war_document`'s adapter through ``register_parser``.
3. **Dispatch the projection per layout.**  A ``ParsedRecord`` row cannot
   carry "this row is about a couple" or "this row's parent cell is a
   relationship claim", so the generic record projection must not see these
   rows: route them to :func:`project_war_document`, exactly as S02's wiring
   notes require for PROSE/SPOUSE.
4. **Bump ``non_bessarabian.PARSER_VERSION``.**  These documents are cached
   today under ``PROSE``/``OTHERH``/``UNKNOWN`` with no records; a cache hit
   returns the old classification without re-sniffing, so the bump is what
   lets the new detection ever see them.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from enum import Enum
from typing import Sequence

# Cycle-free by D200: candidate_facts imports no odessa_tool module.
from .candidate_facts import CandidateFact, candidate_stable_id

logger = logging.getLogger("odessa")

#: Parser-version stamp for these layouts.  Fold it into
#: ``non_bessarabian.PARSER_VERSION`` at wiring time: the parsed-document
#: cache keys on that value (see the module docstring's wiring step 4).
PARSER_VERSION = "1"

#: ``CandidateFact.format`` carries a plain string (D200), so the module names
#: its own bucket value.  S06 maps it onto the registry's ``DocumentFormat``.
WAR_FORMAT = "WAR"

#: Bucket-level refusals.  Each names a property of the document, so the same
#: bytes always refuse the same way and the answer is cacheable.
REFUSAL_WAR_LAYOUT = "war-layout-unreadable"
REFUSAL_WAR_AMBIGUOUS = "war-layout-ambiguous"
REFUSAL_WAR_COLUMNS = "war-columns-unreliable"
REFUSAL_WAR_SECTIONS = "war-sections-unreliable"

#: The note written when a relationship cell names only a given name.
NOTE_PARENT_GIVEN_NAME_ONLY = "war-parent-given-name-only"

#: How far into the document the column header may sit.  The War Records
#: documents carry a title, a copyright block and a note section before the
#: table; the measured worst case in the real corpus is line 58
#: (``dai305a``), and 80 keeps a margin without letting the scan drift into a
#: second table.
_HEADER_SCAN_LINES = 80

#: The fewest non-blank rows the hybrid splitter requires, mirrored from
#: ``registers._MIN_DATA_ROWS`` so a document below the splitter's floor is
#: refused as unreliable columns rather than as a missing header.
_MIN_DATA_ROWS = 5

#: A document must say what collection it belongs to before any column shape is
#: trusted.  Content only: the URL never selects a layout.  The alternatives
#: are the collection names the real documents print in their own front
#: matter, so an unrelated register with the same column geometry is never
#: claimed by this module.
_WAR_MARKER_RE = re.compile(
    r"(?i:Deutsches\s+Auslands?-Institut)"
    r"|(?i:DAI\s+(?:Film\s+)?T?81)"
    r"|(?i:Captured\s+German\s+Documents)"
    r"|(?i:Odessa\s+Province\s+Executions)"
    r"|(?i:Neues\s+Leben)"
    r"|(?i:Beresan\s+District\s*-\s*Repressions)"
    r"|(?i:Bessarabian\s+Resettlement)"
)

#: A column header's label tokens: runs of two or more spaces, exactly as the
#: fixed-width columns themselves are separated.  The token's start column is
#: kept by ``registers._header_tokens``; this module only needs the labels.
_NAME_LABEL_RE = re.compile(r"\b(?:name|surname|last|given|first)\b", re.IGNORECASE)
_DAY_MONTH_LABEL_RE = re.compile(r"(?:\bd\s*/\s*m\b|\bbday\b)", re.IGNORECASE)
_DEATH_LABEL_RE = re.compile(r"\b(?:died|death)\b", re.IGNORECASE)
_YEAR_LABEL_RE = re.compile(r"\byear\b", re.IGNORECASE)
_PLACE_LABEL_RE = re.compile(r"\b(?:place|birthplace)\b", re.IGNORECASE)
_AGE_LABEL_RE = re.compile(r"\bage\b", re.IGNORECASE)
_CENSUS_LABEL_RE = re.compile(r"\bcens(?:us)?\b", re.IGNORECASE)
_VILLAGE_LABEL_RE = re.compile(r"\bvillage\b", re.IGNORECASE)
_CONTEXT_LABEL_RE = re.compile(
    r"\b(?:profession|trade|film|frame|page|village|age|cens(?:us)?)\b",
    re.IGNORECASE,
)

#: The single-letter column labels the marriage indexes explain in a legend
#: line ("A - Age of Husband At Marriage", "C - Year Married").  Only a letter
#: whose legend text says "year" is read; every other letter stays unread.
_LEGEND_RE = re.compile(r"^\s*([A-Z])\s*-\s*(?P<meaning>\S.*)$")

#: The year a stated date/age cell carries.  Four digits with no adjacent
#: digit; 1400-2099 covers every year the corpus prints.
_YEAR_RE = re.compile(r"(?<!\d)(1[4-9]\d\d|20\d\d)(?!\d)")

#: A standalone dashed rule under a header (``----- ----- ----``).
_SECTION_RULE_RE = re.compile(r"^[\s\-=_*]+$")

#: A family-group sheet's own row labels.  Those rows are a SHEET, not a War
#: Records index, even when the file sits in the War Records directory and its
#: header has the same date/place words.
_SHEET_LABEL_ROW_RE = re.compile(r"^\s*(?:husband|wife|children|father|mother)\s*:", re.IGNORECASE)

#: A cell that names nobody: the transcriber's placeholder forms.
_PLACEHOLDER_CELLS = frozenset(
    {"", "-", "--", "---", "?", "??", "???", "____", "_____", "n/a", "none"}
)


class WarLayout(str, Enum):
    """The War Records layouts this module has a grammar for."""

    MARRIAGE = "WAR-MARRIAGE"
    BIRTH = "WAR-BIRTH"
    EXECUTION = "WAR-EXECUTION"
    INDEX = "WAR-INDEX"


class WarRefusal(Exception):
    """A document-deterministic refusal, mirroring ``ParsingRefusal``."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# ---------------------------------------------------------------------------
# The persons-and-edges row model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WarPerson:
    """One identity a row states, with the data the same row states for it.

    ``role`` is the document's own label for the cell (``"person"``,
    ``"husband"``, ``"wife"``, ``"spouse"``); it is never inferred from a name.
    ``sex`` is likewise the row's own statement: a labelled Husband/Wife column
    states it, a name never does (D-14).  Dates and places are kept verbatim
    from the cell; ``None`` means "the parser did not read it", never that the
    source was blank.
    """

    name: str
    role: str
    sex: str | None = None
    birth_date: str | None = None
    birth_place: str | None = None
    death_date: str | None = None
    death_place: str | None = None


@dataclass(frozen=True)
class WarEdge:
    """One relationship a row states, anchored on one of its endpoints.

    ``kind`` is ``"parent-child"`` or ``"marriage"``.  For a parent-child edge
    ``anchor`` is the parent the row names and ``relative`` is the child (the
    row's own person); for a marriage the two endpoints are in the document's
    own order with the direction-free role ``"spouse"``.  Each side's stated
    data travels with the edge so the gates and the review candidate can judge
    both endpoints without re-reading the row; absence stays ``None``.
    """

    kind: str
    role: str
    anchor: str
    relative: str
    anchor_birth_date: str | None = None
    anchor_birth_place: str | None = None
    relative_birth_date: str | None = None
    relative_birth_place: str | None = None
    anchor_sex: str | None = None
    relative_sex: str | None = None
    event_date: str | None = None
    event_place: str | None = None


@dataclass(frozen=True)
class WarRecord:
    """One record as the layout states it: persons, edges and provenance.

    ``kind`` summarizes what the row stated: ``"marriage"`` when it proposed a
    marriage, ``"parent-child"`` when it proposed at least one parent-child
    edge, ``"birth"``/``"death"`` when it stated that event about its own
    person, and ``"person"`` when it stated no relationship and no vital event
    this module reads.  ``raw_line`` is the record's own verbatim source line --
    the record's honest evidence granularity.  ``notes`` holds the INV-03
    rejection codes and the named unreadable-cell notes; they are name-free and
    never written to a log line.
    """

    row_index: int
    raw_line: str
    kind: str
    persons: tuple[WarPerson, ...] = ()
    edges: tuple[WarEdge, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class WarDetection:
    """A content-sniffed answer: the layout, where its header sits, why not."""

    layout: WarLayout | None
    header_line_index: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class WarDocument:
    """A parsed document: its layout, records and cache-relevant provenance."""

    layout: WarLayout | None
    parser_version: str = PARSER_VERSION
    records: tuple[WarRecord, ...] = ()
    refusal_reason: str | None = None
    header_line_index: int | None = None
    document_url: str = ""

    @property
    def named_person_count(self) -> int:
        """How many person mentions the document states (not distinct people)."""
        return sum(len(record.persons) for record in self.records)

    @property
    def edge_count(self) -> int:
        """How many relationship edges the document states after the gates."""
        return sum(len(record.edges) for record in self.records)


# ---------------------------------------------------------------------------
# Detection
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


def _year_int(value: str | None) -> int | None:
    """A stated date's four-digit year as a candidate's ``int``, or ``None``."""
    year = _year_text(value)
    return int(year) if year else None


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


def _identity(given: str, surname: str):
    """The INV-02 identity key, through the process-wide variant table.

    Mirrors ``non_bessarabian._identity`` and ``registers._variants``: the
    table is read once per process and matching never uses edit distance.
    """
    global _variant_table_cache
    if _variant_table_cache is None:
        from .normalization import load_variant_table

        _variant_table_cache = load_variant_table()
    from .normalization import person_identity_key

    return person_identity_key(given, surname, _variant_table_cache)


_variant_table_cache = None


def _name_from_cell(cell: str | None) -> str | None:
    """A name cell as an identity-usable ``Surname, Given`` name, or ``None``.

    Every layout here prints names in that one form.  The check reuses
    ``extraction._looks_like_name`` (capitalised start, no digits, no runs of
    spaces, a bounded word count) and then requires ``split_full_name`` to
    yield both parts: a bare surname, a placeholder or a descriptor names
    nobody, and an endpoint that cannot become a node is not a claim.  Nothing
    is repaired and no two spellings are compared (INV-02).
    """
    from .extraction import _looks_like_name, split_full_name

    name = _clean_cell(cell)
    if not name or _is_placeholder(name):
        return None
    if not _looks_like_name(name):
        return None
    if "," not in name:
        return None
    given, surname = split_full_name(name)
    if not given or not surname:
        return None
    return name


def _cell_birth_place(cell: str | None) -> str | None:
    """A place cell as a place, or ``None`` when it states none."""
    place = _clean_cell(cell)
    if not place or _is_placeholder(place):
        return None
    return place


def _stated_date(cell: str | None) -> str | None:
    """A date cell as stated, or ``None`` when it is blank/placeholder."""
    value = _clean_cell(cell)
    if not value or _is_placeholder(value):
        return None
    return value


def _legend_letters(text: str) -> dict[str, str]:
    """The document's own ``A - meaning`` legend, as ``{letter: meaning}``.

    Only the first column of the document is scanned: the legend sits in the
    front matter of every measured marriage index.  A later ``A -`` inside a
    remarks cell is far past the first table and never read.
    """
    legend: dict[str, str] = {}
    for line in text.splitlines()[:_HEADER_SCAN_LINES]:
        match = _LEGEND_RE.match(line)
        if not match:
            continue
        letter = match.group(1)
        meaning = _clean_cell(match.group("meaning"))
        if meaning:
            legend.setdefault(letter, meaning)
    return legend


def _labels(line: str) -> list[str]:
    """A header line's label tokens, separated by runs of two or more spaces."""
    from .registers import _header_tokens

    return [label for _, label in _header_tokens(line)]


def _is_repeated_header(line: str, labels: Sequence[str]) -> bool:
    """Does ``line`` restate the document's own column header?

    Two or more of the header's labels appearing in the same order is a
    section compilation, not a data row; this parser cannot establish the
    section boundary and refuses.  Dashed rules are not headers.
    """
    stripped = line.strip()
    if not stripped or _SECTION_RULE_RE.match(stripped):
        return False
    normalised = " ".join(stripped.split())
    candidates = [
        " ".join(label.split())
        for label in labels
        if len(label.strip()) > 1
    ]
    shared = [label for label in candidates if label in normalised]
    return len(shared) >= max(2, len(candidates) // 2) and bool(
        re.search(r"[A-Za-z]{2,}", stripped)
    )


def _row_states_a_sheet_label(line: str) -> bool:
    """Is this row a family-group sheet's labelled row (``husband: ...``)?"""
    return bool(_SHEET_LABEL_ROW_RE.match(line))


def _classify_header(header: str) -> WarLayout | None:
    """The layout one column header states, or ``None``.

    Every branch requires a name-ish label: a table with no name column names
    nobody this module could emit.  The order matters and is the document's
    own semantics: a couple index has a spouse column; the executions list has
    ``Father`` and ``Died``; a birth index has a date/year/place; the index
    family is the residue inside the war marker.
    """
    labels = _labels(header)
    if len(labels) < 3:
        return None
    lows = [label.lower() for label in labels]
    has_spouse = any("spouse" in low for low in lows)
    has_husband = any("husband" in low for low in lows)
    has_wife = any("wife" in low for low in lows)
    # A couple index names its own person through the Husband/Wife label, not
    # a separate Name column, so those role words are name-ish evidence too.
    has_name = (
        any(_NAME_LABEL_RE.search(low) for low in lows)
        or has_husband
        or has_wife
        or has_spouse
    )
    if not has_name:
        return None
    has_father = any("father" in low for low in lows)
    has_died = any(_DEATH_LABEL_RE.search(low) for low in lows)
    has_birth = any(
        _DAY_MONTH_LABEL_RE.search(low)
        or _YEAR_LABEL_RE.search(low)
        or "born" in low
        or "birth" in low
        for low in lows
    )
    has_place = any(_PLACE_LABEL_RE.search(low) for low in lows)
    has_context = any(_CONTEXT_LABEL_RE.search(low) for low in lows)

    if has_spouse and (has_husband or has_name):
        return WarLayout.MARRIAGE
    if has_husband and has_wife:
        return WarLayout.MARRIAGE
    if has_father and has_died:
        return WarLayout.EXECUTION
    if has_birth and (has_place or has_father):
        return WarLayout.BIRTH
    if has_context:
        return WarLayout.INDEX
    return None


def detect_war_layout(text: str | None) -> WarDetection:
    """Classify a War Records document into one of the layouts read here.

    Content only: the URL never selects a layout.  The document must print one
    of the collection markers in :data:`_WAR_MARKER_RE` before any column shape
    is trusted, which is what keeps a Bessarabian register with the same
    geometry out of this bucket.  The scan is bounded by
    :data:`_HEADER_SCAN_LINES`.

    * no text -> ``empty-document``;
    * no war marker, or no header carrying a grammar -> ``war-layout-unreadable``;
    * one header claiming two different layouts -> ``war-layout-ambiguous``;
    * two headers of the same layout (a section compilation) -> the registry's
      ``conflicting-headers`` name, kept identical so a cached refusal means
      the same thing when the dispatch moves here;
    * a header followed by family-sheet ``husband:``/``wife:`` rows is a SHEET,
      not a War Records index, and refuses ``war-layout-unreadable``.
    """
    if text is None or not text.strip():
        return WarDetection(layout=None, reason="empty-document")
    if _WAR_MARKER_RE.search(text) is None:
        return WarDetection(layout=None, reason=REFUSAL_WAR_LAYOUT)

    from .non_bessarabian import _is_columnar_line

    legend = _legend_letters(text)
    lines = text.splitlines()
    claims: list[tuple[int, WarLayout]] = []
    for index, line in enumerate(lines[:_HEADER_SCAN_LINES]):
        if not _is_columnar_line(line):
            continue
        layout = _classify_header(line)
        if layout is None:
            continue
        following = [raw for raw in lines[index + 1:] if raw.strip()]
        if len(following) < _MIN_DATA_ROWS:
            continue
        if any(_row_states_a_sheet_label(raw) for raw in following[:6]):
            return WarDetection(layout=None, reason=REFUSAL_WAR_LAYOUT)
        claims.append((index, layout))

    if not claims:
        return WarDetection(layout=None, reason=REFUSAL_WAR_LAYOUT)

    layouts = {layout for _, layout in claims}
    if len(layouts) > 1:
        return WarDetection(layout=None, reason=REFUSAL_WAR_AMBIGUOUS)
    if len(claims) > 1:
        return WarDetection(layout=None, reason="conflicting-headers")
    index, layout = claims[0]
    return WarDetection(layout=layout, header_line_index=index)


def is_war_document(text: str | None) -> bool:
    """Does this document belong to one of the layouts read here?"""
    return detect_war_layout(text).layout is not None


# ---------------------------------------------------------------------------
# Column bands
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Bands:
    """The header's established cuts and the role -> band indices they carry."""

    cuts: list[int]
    labels: list[str]
    name: tuple[int, ...]
    father: int | None
    mother: int | None
    spouse: int | None
    own: int | None
    year: int | None
    day_month: int | None
    place: int | None
    combined: int | None
    died: int | None


def _band_roles(labels: Sequence[str], legend: dict[str, str]) -> _Bands | None:
    """Map a header's bands onto the cells each layout reads.

    Labels are matched, never positions: the hybrid splitter snaps header
    offsets onto data gutters, so a label may straddle two real columns and be
    split ("Year Birth" | "Place").  A name is allowed to span two bands
    (``Name,`` + ``first``), because the splitter separates the two words while
    the data prints them as one comma-form name.
    """
    name: list[int] = []
    father = mother = spouse = own = year = day_month = place = combined = died = None
    for index, label in enumerate(labels):
        low = label.lower()
        if _PLACE_LABEL_RE.search(low):
            if _YEAR_LABEL_RE.search(low) and combined is None:
                combined = index
            elif place is None:
                place = index
            continue
        if _DEATH_LABEL_RE.search(low):
            if died is None:
                died = index
            continue
        if _DAY_MONTH_LABEL_RE.search(low):
            if day_month is None:
                day_month = index
            continue
        if "father" in low:
            if father is None:
                father = index
            continue
        if "mother" in low:
            if mother is None:
                mother = index
            continue
        if "husband" in low:
            if own is None:
                own = index
            continue
        if "wife" in low:
            if spouse is None:
                spouse = index
            continue
        if "spouse" in low:
            if spouse is None:
                spouse = index
            continue
        if _YEAR_LABEL_RE.search(low):
            if year is None:
                year = index
            continue
        if "born" in low:
            # The executions list's "Born" column holds a bare year, and a
            # birth index's "Born" may hold a day+month; reading the cell
            # verbatim is correct either way.
            if day_month is None:
                day_month = index
            continue
        if _NAME_LABEL_RE.search(low):
            name.append(index)
            continue
        if re.fullmatch(r"[A-Z]", label) and label in legend:
            meaning = legend[label]
            if "year" in meaning.casefold() and year is None:
                year = index

    if not name and own is None:
        # A couple index states its own person through the Husband label; a
        # birth/execution/index layout must still print a name column.
        return None
    return _Bands(
        cuts=[],
        labels=list(labels),
        name=tuple(name),
        father=father,
        mother=mother,
        spouse=spouse,
        own=own,
        year=year,
        day_month=day_month,
        place=place,
        combined=combined,
        died=died,
    )


def _band(fields: Sequence[str], index: int | None) -> str:
    """One row's cell for a band index, or "" when the band is absent."""
    if index is None or index >= len(fields):
        return ""
    return fields[index].strip()


def _joined_band(fields: Sequence[str], indices: Sequence[int]) -> str:
    """A name spread over consecutive bands, rejoined verbatim.

    ``Name,`` + ``first`` becomes ``Name, first``; the bands are taken in the
    document's own order and joined with one space, so no character is dropped
    or repaired.  A band that already ends in a comma keeps it adjacent to the
    following word (``Kurz,`` + ``Balthasar`` -> ``Kurz, Balthasar``).
    """
    parts = [fields[index].strip() for index in indices if index < len(fields)]
    return " ".join(part for part in parts if part)


def _row_fits_cuts(row: str, starts: Sequence[int]) -> bool:
    """Does this row's text respect every fixed-width column boundary?

    A boundary is respected when the character before it is a space (or the
    row ends first).  A long name that runs past its band breaks that rule,
    and such a row is skipped rather than read with shifted cells.
    """
    return all(
        cut > len(row) or row[cut - 1] == " "
        for cut in starts[1:]
    )


def _header_started_cuts(header: str, body: Sequence[str]):
    """The header's own token starts, validated against the data cells.

    The hybrid splitter snaps a header offset onto the nearest data boundary,
    which is what makes it robust for wide label bands.  A table whose numeric
    columns are one character wide (the marriage indexes' ``A``/``B``/``C``/
    ``D``/``E``) can make two of those letters snap onto one boundary, and the
    splitter then refuses the document rather than misalign a band.  This
    fallback keeps the header's own starts -- which ARE the column starts in
    those documents -- after checking that every label fits inside its band
    and that at least nine rows in ten respect every boundary.  The rare row
    whose long name overruns a band is dropped, not misread; a header that
    most rows do not match still refuses.
    """
    from .registers import _data_rows, _header_tokens

    rows = _data_rows(body)
    if len(rows) < _MIN_DATA_ROWS:
        return None
    tokens = _header_tokens(header)
    if len(tokens) < 3 or tokens[0][0] != 0:
        return None
    starts = [start for start, _ in tokens]
    if len(set(starts)) != len(starts):
        return None
    for (start, label), following in zip(
        tokens, starts[1:] + [len(header) + 1]
    ):
        if start + len(label) > following:
            return None
    readable = [row for row in rows if _row_fits_cuts(row, starts)]
    if len(readable) < _MIN_DATA_ROWS:
        return None
    if len(readable) * 10 < len(rows) * 9:
        return None
    return starts, [label for _, label in tokens], readable


def _established_bands(text: str, detection: WarDetection) -> tuple[_Bands, list[str], list[str]]:
    """The document's cuts, roles and body rows, or a named refusal.

    The column geometry is **not** re-implemented here: it comes from the same
    hybrid splitter every register parser uses (``registers._column_cuts``),
    whose row predicate is the comma-form name row every readable War Records
    index prints.  A document whose bands cannot be established, or whose body
    restates its header, refuses rather than emitting misaligned people.
    """
    if detection.header_line_index is None:
        raise WarRefusal(REFUSAL_WAR_LAYOUT)
    from .registers import _column_cuts, _data_rows

    lines = text.splitlines()
    header = lines[detection.header_line_index]
    body = lines[detection.header_line_index + 1:]
    labels = _labels(header)
    for raw in body:
        if _is_repeated_header(raw, labels):
            raise WarRefusal(REFUSAL_WAR_SECTIONS)
    established = _column_cuts(header, body)
    if established is None:
        fallback = _header_started_cuts(header, body)
        if fallback is None:
            raise WarRefusal(REFUSAL_WAR_COLUMNS)
        cuts, cut_labels, rows = fallback
    else:
        cuts, cut_labels = established
        rows = _data_rows(body)
    if len(rows) < _MIN_DATA_ROWS:
        raise WarRefusal(REFUSAL_WAR_COLUMNS)
    bands = _band_roles(cut_labels, _legend_letters(text))
    if bands is None:
        raise WarRefusal(REFUSAL_WAR_COLUMNS)
    return _Bands(
        cuts=cuts,
        labels=bands.labels,
        name=bands.name,
        father=bands.father,
        mother=bands.mother,
        spouse=bands.spouse,
        own=bands.own,
        year=bands.year,
        day_month=bands.day_month,
        place=bands.place,
        combined=bands.combined,
        died=bands.died,
    ), rows, cut_labels


def _birth_cells(
    fields: Sequence[str], bands: _Bands
) -> tuple[str | None, str | None]:
    """The row's stated ``(birth_date, birth_place)``, never guessed.

    A header may print ``D/M`` and ``Year`` as separate bands, or fuse them
    into one ``Year Place`` band.  In the fused case the year is the four-digit
    run and the place is the remainder of the same cell, so a year is never
    read as a place and no place is invented from an empty cell.
    """
    day_month = _stated_date(_band(fields, bands.day_month))
    year = _year_text(_band(fields, bands.year))
    place = _cell_birth_place(_band(fields, bands.place))
    if bands.combined is not None:
        cell = _stated_date(_band(fields, bands.combined))
        if cell:
            match = _YEAR_RE.search(cell)
            if match:
                if year is None:
                    year = match.group(1)
                if place is None:
                    tail = _clean_cell(cell[match.end():])
                    place = tail or None
            elif place is None:
                place = cell
    if day_month and year:
        birth_date = f"{day_month} {year}"
    else:
        birth_date = day_month or year
    return birth_date, place


# ---------------------------------------------------------------------------
# INV-03 gates
# ---------------------------------------------------------------------------


def _person_for_gate(
    name: str,
    index: int,
    *,
    birth_date: str | None = None,
    birth_place: str | None = None,
    death_date: str | None = None,
    death_place: str | None = None,
    sex: str | None = None,
):
    """A gate-only Person for one endpoint; no graph and no identity suffix."""
    from .models import Person

    given, surname = _split_name(name)
    return Person(
        id=f"war-gate-{index}",
        primary_given=given,
        primary_surname=surname,
        birth_year=_year_text(birth_date),
        birth_place=birth_place,
        death_year=_year_text(death_date),
        death_place=death_place,
        sex=sex,
    )


def _gate_parent_child(edge: WarEdge, index: int) -> str | None:
    """The INV-03 rejection code for one parent-child edge, or ``None``."""
    from .sanity import check_parent_child

    parent_identity = _identity_of(edge.anchor)
    child_identity = _identity_of(edge.relative)
    if parent_identity is not None and parent_identity == child_identity:
        return "war-parent-child-endpoints-are-one-identity"

    parent = _person_for_gate(
        edge.anchor,
        index,
        birth_date=edge.anchor_birth_date,
        birth_place=edge.anchor_birth_place,
        sex=edge.anchor_sex,
    )
    child = _person_for_gate(
        edge.relative,
        index + 1,
        birth_date=edge.relative_birth_date,
        birth_place=edge.relative_birth_place,
        sex=edge.relative_sex,
    )
    violation = check_parent_child(parent, child)
    if violation is None:
        return None
    return f"war-parent-child-chronology: {violation.reason}"


def _gate_marriage(edge: WarEdge, index: int) -> str | None:
    """The INV-03 rejection code for one marriage edge, or ``None``."""
    from .sanity import check_marriage, check_spouse_sex

    anchor_identity = _identity_of(edge.anchor)
    relative_identity = _identity_of(edge.relative)
    if anchor_identity is not None and anchor_identity == relative_identity:
        return "war-marriage-endpoints-are-one-identity"

    anchor = _person_for_gate(
        edge.anchor,
        index,
        birth_date=edge.anchor_birth_date,
        birth_place=edge.anchor_birth_place,
        sex=edge.anchor_sex,
    )
    relative = _person_for_gate(
        edge.relative,
        index + 1,
        birth_date=edge.relative_birth_date,
        birth_place=edge.relative_birth_place,
        sex=edge.relative_sex,
    )
    violation = check_spouse_sex(anchor, relative)
    if violation is not None:
        return f"war-marriage-sex: {violation.reason}"
    violation = check_marriage(anchor, relative, _year_text(edge.event_date))
    if violation is not None:
        return f"war-marriage-chronology: {violation.reason}"
    return None


def _apply_gates(
    edges: Sequence[WarEdge], row_index: int
) -> tuple[tuple[WarEdge, ...], tuple[str, ...]]:
    """Run every proposed edge through the INV-03 gates.

    Returns the surviving edges and one name-free code per rejected edge.  A
    rejection never removes a person: the caller keeps ``persons`` verbatim,
    which is INV-03's "a failed check rejects the edge, never the person".
    """
    kept: list[WarEdge] = []
    notes: list[str] = []
    for offset, edge in enumerate(edges):
        index = row_index * 10 + offset
        if edge.kind == "parent-child":
            reason = _gate_parent_child(edge, index)
        elif edge.kind == "marriage":
            reason = _gate_marriage(edge, index)
        else:  # pragma: no cover - the parsers only build the two kinds
            reason = f"war-unknown-edge-kind: {edge.kind}"
        if reason is None:
            kept.append(edge)
        else:
            notes.append(reason)
    return tuple(kept), tuple(notes)


# ---------------------------------------------------------------------------
# Per-layout parsers
# ---------------------------------------------------------------------------


def _detection_for(text: str, layout: WarLayout) -> WarDetection:
    """The document's detection, refusing when it is not ``layout``."""
    detection = detect_war_layout(text)
    if detection.layout is not layout:
        raise WarRefusal(REFUSAL_WAR_LAYOUT)
    return detection


def _role_sex(role: str | None) -> str | None:
    """The sex a labelled role band states, or ``None`` (D-14)."""
    if role == "husband":
        return "M"
    if role == "wife":
        return "F"
    return None


def _band_role(labels: Sequence[str], index: int | None) -> str:
    """The document's own role word for one band, or ``"person"``.

    A ``Husband``/``Wife`` label states the endpoint's role and, through
    :func:`_role_sex`, D-14's record-stated sex; a plain ``Spouse`` label is
    direction-free and states no sex.
    """
    if index is None or index >= len(labels):
        return "person"
    low = labels[index].lower()
    if "husband" in low:
        return "husband"
    if "wife" in low:
        return "wife"
    if "spouse" in low:
        return "spouse"
    return "person"


def _parent_edge(
    cell: str | None,
    *,
    parent_role: str,
    parent_sex: str,
    child: WarPerson,
    row_index: int,
) -> tuple[WarEdge | None, str | None]:
    """A fully-named parent cell as an edge, or a name-free note.

    A cell that prints only a given name (the executions list's patronymic
    ``Father`` column, the census ``father`` column) cannot become a node
    (INV-02); inheriting the child's surname would be a naming-convention
    guess reserved for M071/S05's anchor.  It is named here as
    ``war-parent-given-name-only`` and no edge is proposed.
    """
    cleaned = _clean_cell(cell)
    if not cleaned or _is_placeholder(cleaned):
        return None, None
    parent = _name_from_cell(cleaned)
    if parent is None:
        # A single usable word is the patronymic/given-name-only shape; a
        # multi-word cell that still fails is a misread column, and the same
        # note is the honest answer for both.
        return None, NOTE_PARENT_GIVEN_NAME_ONLY
    return (
        WarEdge(
            kind="parent-child",
            role=parent_role,
            anchor=parent,
            relative=child.name,
            anchor_sex=parent_sex,
            relative_birth_date=child.birth_date,
            relative_birth_place=child.birth_place,
        ),
        None,
    )


def parse_marriage_records(text: str) -> tuple[WarRecord, ...]:
    """Read a War Records couple index into persons-and-edges records.

    Each row states two people and (when both cells are readable) their
    marriage.  The marriage year is read only from a band the header calls
    ``Year`` or a single letter the document's own legend explains as the year
    married; the letters for ages and children stay unread.  A row with a
    blank/placeholder spouse cell states one person and no edge -- absence is
    honest, never borrowed from a neighbour.  A row that names nobody is
    counted and skipped (the row-level-skip contract every parser here
    follows); a document with no readable row at all refuses
    ``war-columns-unreliable``.
    """
    detection = _detection_for(text, WarLayout.MARRIAGE)
    bands, rows, _ = _established_bands(text, detection)
    if bands.spouse is None or (
        bands.own is None and not bands.name
    ):
        raise WarRefusal(REFUSAL_WAR_COLUMNS)

    records: list[WarRecord] = []
    skipped = 0
    for row_index, raw in enumerate(rows):
        from .registers import _cut

        fields = _cut(raw, bands.cuts)
        own_cell = _band(fields, bands.own) if bands.own is not None else ""
        if not own_cell:
            own_cell = _joined_band(fields, bands.name)
        spouse_cell = _band(fields, bands.spouse)
        own_name = _name_from_cell(own_cell)
        spouse_name = _name_from_cell(spouse_cell)
        if own_name is None and spouse_name is None:
            skipped += 1
            continue

        own_role = _band_role(bands.labels, bands.own) if bands.own is not None else "person"
        spouse_role = _band_role(bands.labels, bands.spouse)
        persons: list[WarPerson] = []
        if own_name is not None:
            persons.append(
                WarPerson(name=own_name, role=own_role, sex=_role_sex(own_role))
            )
        if spouse_name is not None:
            persons.append(
                WarPerson(
                    name=spouse_name,
                    role="spouse",
                    sex=_role_sex(spouse_role),
                )
            )
        if own_name is None or spouse_name is None:
            records.append(
                WarRecord(
                    row_index=row_index,
                    raw_line=raw.rstrip(),
                    kind="person",
                    persons=tuple(persons),
                )
            )
            continue

        event_date = _stated_date(_band(fields, bands.year))
        if event_date is not None and not _YEAR_RE.fullmatch(event_date):
            event_date = _year_text(event_date) or event_date
        edge = WarEdge(
            kind="marriage",
            role="spouse",
            anchor=own_name,
            relative=spouse_name,
            anchor_sex=_role_sex(own_role),
            relative_sex=_role_sex(spouse_role),
            event_date=event_date,
        )
        edges, notes = _apply_gates((edge,), row_index)
        records.append(
            WarRecord(
                row_index=row_index,
                raw_line=raw.rstrip(),
                kind="marriage",
                persons=tuple(persons),
                edges=edges,
                notes=notes,
            )
        )

    if not records:
        raise WarRefusal(REFUSAL_WAR_COLUMNS)
    return tuple(records)


def parse_birth_records(text: str) -> tuple[WarRecord, ...]:
    """Read a War Records birth/Ahnentafel index into person and edge records.

    Each readable row states one person's birth (a day+month/year cell and/or a
    place cell).  Its Father/Mother cells propose a parent-child edge only when
    the cell prints a full ``Surname, Given`` name; a given-name-only cell is
    the name-free note :data:`NOTE_PARENT_GIVEN_NAME_ONLY`.  The parent edge is
    anchored on the parent, with the row's own person as the child -- the shape
    the review gate and the subject-relative projection both require.
    """
    detection = _detection_for(text, WarLayout.BIRTH)
    bands, rows, _ = _established_bands(text, detection)
    if not bands.name:
        raise WarRefusal(REFUSAL_WAR_COLUMNS)
    if bands.day_month is None and bands.year is None and bands.combined is None:
        raise WarRefusal(REFUSAL_WAR_COLUMNS)

    records: list[WarRecord] = []
    skipped = 0
    for row_index, raw in enumerate(rows):
        from .registers import _cut

        fields = _cut(raw, bands.cuts)
        name = _name_from_cell(_joined_band(fields, bands.name))
        if name is None:
            skipped += 1
            continue
        birth_date, birth_place = _birth_cells(fields, bands)
        child = WarPerson(
            name=name,
            role="person",
            birth_date=birth_date,
            birth_place=birth_place,
        )
        edges: list[WarEdge] = []
        notes: list[str] = []
        for band, sex in ((bands.father, "M"), (bands.mother, "F")):
            if band is None:
                continue
            edge, note = _parent_edge(
                _band(fields, band),
                parent_role="parent",
                parent_sex=sex,
                child=child,
                row_index=row_index,
            )
            if note is not None:
                notes.append(note)
            if edge is not None:
                edges.append(edge)
        kept, gate_notes = _apply_gates(tuple(edges), row_index)
        records.append(
            WarRecord(
                row_index=row_index,
                raw_line=raw.rstrip(),
                kind=(
                    "parent-child"
                    if kept
                    else ("birth" if birth_date or birth_place else "person")
                ),
                persons=(child,),
                edges=kept,
                notes=tuple(notes) + gate_notes,
            )
        )

    if not records:
        raise WarRefusal(REFUSAL_WAR_COLUMNS)
    return tuple(records)


def parse_execution_records(text: str) -> tuple[WarRecord, ...]:
    """Read the Odessa Province execution list into person records.

    A row states the executed person's name, birth year and death.  Its Father
    cell is the patronymic given name only; it is a name-free note, never a
    parent edge (see :func:`_parent_edge`).  The row is about its own person,
    so the projection may emit that person's birth/death fact when the crawl
    subject is that person.
    """
    detection = _detection_for(text, WarLayout.EXECUTION)
    bands, rows, _ = _established_bands(text, detection)
    if bands.died is None:
        raise WarRefusal(REFUSAL_WAR_COLUMNS)

    records: list[WarRecord] = []
    skipped = 0
    for row_index, raw in enumerate(rows):
        from .registers import _cut

        fields = _cut(raw, bands.cuts)
        name = _name_from_cell(_joined_band(fields, bands.name))
        if name is None:
            skipped += 1
            continue
        birth_date, _ = _birth_cells(fields, bands)
        death_date = _stated_date(_band(fields, bands.died))
        notes: tuple[str, ...] = ()
        if bands.father is not None and _clean_cell(_band(fields, bands.father)):
            notes = (NOTE_PARENT_GIVEN_NAME_ONLY,)
        records.append(
            WarRecord(
                row_index=row_index,
                raw_line=raw.rstrip(),
                kind="death" if death_date else "person",
                persons=(
                    WarPerson(
                        name=name,
                        role="person",
                        birth_date=birth_date,
                        death_date=death_date,
                    ),
                ),
                notes=notes,
            )
        )

    if not records:
        raise WarRefusal(REFUSAL_WAR_COLUMNS)
    return tuple(records)


def parse_index_records(text: str) -> tuple[WarRecord, ...]:
    """Read a remaining War Records person index into name-mention records.

    The row states a person and context this parser does not turn into a vital
    event (a profession, a village, an age at the census).  It names that
    person and says nothing else this module Siedkamp claim, so a record carries
    the name only -- the same honest reading the LAND layout takes
    (M071/S02).  A Father cell, where present, is the given-name-only note.
    """
    detection = _detection_for(text, WarLayout.INDEX)
    bands, rows, _ = _established_bands(text, detection)
    if not bands.name:
        raise WarRefusal(REFUSAL_WAR_COLUMNS)

    records: list[WarRecord] = []
    skipped = 0
    for row_index, raw in enumerate(rows):
        from .registers import _cut

        fields = _cut(raw, bands.cuts)
        name = _name_from_cell(_joined_band(fields, bands.name))
        if name is None:
            skipped += 1
            continue
        notes: tuple[str, ...] = ()
        if bands.father is not None and _clean_cell(_band(fields, bands.father)):
            notes = (NOTE_PARENT_GIVEN_NAME_ONLY,)
        records.append(
            WarRecord(
                row_index=row_index,
                raw_line=raw.rstrip(),
                kind="person",
                persons=(WarPerson(name=name, role="person"),),
                notes=notes,
            )
        )

    if not records:
        raise WarRefusal(REFUSAL_WAR_COLUMNS)
    return tuple(records)


# ---------------------------------------------------------------------------
# Document-level parse
# ---------------------------------------------------------------------------


_PARSERS = {
    WarLayout.MARRIAGE: parse_marriage_records,
    WarLayout.BIRTH: parse_birth_records,
    WarLayout.EXECUTION: parse_execution_records,
    WarLayout.INDEX: parse_index_records,
}


def parse_war_document(text: str | None, url: str = "") -> WarDocument:
    """Detect and parse one War Records document into persons and edges.

    ``url`` is provenance only; it never selects a layout.  Every failure path
    returns an empty record set with a named refusal:

    * detection's own reasons (``empty-document``, ``war-layout-unreadable``,
      ``war-layout-ambiguous``, ``conflicting-headers``);
    * the layout parser's reasons (``war-columns-unreliable``,
      ``war-sections-unreliable``);
    * a parser that raises anything else is ``parser-error`` and contributes no
      records -- a half-emitted record set is never trusted.
    """
    detection = detect_war_layout(text)
    if detection.layout is None:
        return WarDocument(
            layout=None,
            records=(),
            refusal_reason=detection.reason or REFUSAL_WAR_LAYOUT,
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    parser = _PARSERS[detection.layout]
    try:
        records = tuple(parser(text or ""))
    except WarRefusal as exc:
        logger.debug(
            "war parser refused: layout=%s url=%s reason=%s",
            detection.layout.value,
            url,
            exc.reason,
        )
        return WarDocument(
            layout=detection.layout,
            records=(),
            refusal_reason=exc.reason,
            header_line_index=detection.header_line_index,
            document_url=url,
        )
    except Exception as exc:  # fail closed: a broken parser is a refusal
        logger.warning(
            "war parser failed: layout=%s url=%s error=%s",
            detection.layout.value,
            url,
            type(exc).__name__,
        )
        return WarDocument(
            layout=detection.layout,
            records=(),
            refusal_reason="parser-error",
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    logger.debug(
        "war parsed: layout=%s url=%s records=%d",
        detection.layout.value,
        url,
        len(records),
    )
    return WarDocument(
        layout=detection.layout,
        records=records,
        refusal_reason=None,
        header_line_index=detection.header_line_index,
        document_url=url,
    )


def records_as_parsed(document: WarDocument):
    """The document's records in the format-neutral ``ParsedRecord`` shape.

    The registry's seam consumes ``non_bessarabian.ParsedRecord`` rows; this
    adapter lets S06 hand these layouts to it without a second row model.  It
    is a **records-only** conversion and it cannot express "this row is about a
    couple" or "this row's parent cell is a relationship claim", so the
    projection must be dispatched to :func:`project_war_document` rather than
    routed through the generic record projection -- a WAR-BIRTH parent-child
    row would otherwise become a graph ``ParentChildFact`` before review.

    * MARRIAGE -> one ``kind="spouse"`` row per record with a spouse, else one
      ``kind="person"`` row for the single readable person;
    * BIRTH -> one ``kind="parent-child"`` row per surviving parent edge, or one
      ``kind="birth"`` row when the row states a birth and no edge;
    * EXECUTION -> one ``kind="death"`` (or ``kind="person"``) row;
    * INDEX -> one ``kind="person"`` row.
    """
    from .non_bessarabian import ParsedRecord

    records: list[ParsedRecord] = []
    for record in document.records:
        anchor = record.persons[0] if record.persons else None
        if document.layout is WarLayout.MARRIAGE:
            spouse = next(
                (person for person in record.persons if person.role == "spouse"),
                None,
            )
            records.append(
                ParsedRecord(
                    row_index=record.row_index,
                    raw_line=record.raw_line,
                    role=anchor.role if anchor is not None else "person",
                    kind="spouse" if spouse is not None else "person",
                    name=anchor.name if anchor is not None else None,
                    spouse=spouse.name if spouse is not None else None,
                )
            )
            continue
        if document.layout is WarLayout.BIRTH and record.edges:
            for edge in record.edges:
                records.append(
                    ParsedRecord(
                        row_index=record.row_index,
                        raw_line=record.raw_line,
                        role="parent",
                        kind="parent-child",
                        name=edge.anchor,
                        child=edge.relative,
                    )
                )
            continue
        if anchor is None:
            continue
        records.append(
            ParsedRecord(
                row_index=record.row_index,
                raw_line=record.raw_line,
                role="person",
                kind=record.kind,
                name=anchor.name,
                birth_date=anchor.birth_date,
                birth_place=anchor.birth_place,
                death_date=anchor.death_date,
                death_place=anchor.death_place,
                sex=anchor.sex,
            )
        )
    return tuple(records)


# ---------------------------------------------------------------------------
# Subject-relative projection
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class WarResult:
    """The subject-relative projection of one parsed document.

    ``person_facts`` are facts about the crawl subject (INV-01: a record that
    names somebody else is that person's statement, and their own visit Siedkamp
    read it).  ``candidates`` are the relationship claims the document makes
    about the subject, behind the review gate.  ``layout``/``refusal_reason``
    are the per-document observability record.
    """

    person_facts: tuple = ()
    candidates: tuple[CandidateFact, ...] = ()
    layout: WarLayout | None = None
    refusal_reason: str | None = None
    record_count: int = 0


#: The layouts whose row is about its own person, hence may emit a person fact.
PERSON_FACT_LAYOUTS = frozenset(
    {WarLayout.BIRTH, WarLayout.EXECUTION, WarLayout.INDEX}
)


def _fact_for(person: WarPerson, record: WarRecord, url: str):
    """The subject-relative PersonFact one row states about its own person."""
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
    )


def project_war_document(
    document: WarDocument,
    subject_given: str,
    subject_surname: str,
) -> WarResult:
    """Project a parsed document into subject-relative facts/edges.

    INV-01 is exact: only a record that names the crawl subject emits
    anything, and only the claim that includes them.

    * **WAR-MARRIAGE** contributes candidates only.  The row states a couple,
      so the marriage candidate is emitted when *either* endpoint is the
      subject -- unlike the SPOUSE household index (M071/S02), where the row's
      own person is the only legitimate anchor.  The endpoint order is sorted
      (case-insensitive, verbatim) with the direction-free role ``"spouse"``,
      so the same couple stated from either spouse's row is one candidate id
      (D201).  No person fact is minted: an age at marriage is not a birth
      date, so the row states no field a fact could honestly carry.
    * **WAR-BIRTH** contributes one person fact when the row's own person is
      the subject (their stated birth date/place), and parent-child candidates
      from the surviving (gated) edges when either the parent or the child is
      the subject.  The candidate is always anchored on the parent, so a
      re-crawl from the other endpoint yields the identical claim.
    * **WAR-EXECUTION** contributes one person fact when the executed person is
      the subject: their stated birth year and death.  The father cell named
      only a given name, so no edge exists to project.
    * **WAR-INDEX** contributes one name-mention ``PersonFact`` when the row
      names the subject: the document states that person and context, and no
      vital event at all, so the fact carries no dates, no place and no sex.

    Candidates are deduplicated by :func:`candidate_stable_id`, so a document
    that repeats one claim still yields one reviewable candidate.
    """
    result = WarResult(
        layout=document.layout,
        refusal_reason=document.refusal_reason,
        record_count=len(document.records),
    )
    if not document.records or document.layout is None:
        return result

    want = _identity(subject_given, subject_surname)
    seen_candidate: set[str] = set()
    seen_person: set[str] = set()
    person_facts: list = []
    candidates: list[CandidateFact] = []

    def keep(candidate: CandidateFact) -> None:
        candidate_id = candidate_stable_id(candidate)
        if candidate_id in seen_candidate:
            return
        seen_candidate.add(candidate_id)
        candidates.append(candidate)

    for record in document.records:
        if document.layout in PERSON_FACT_LAYOUTS:
            own = next(
                (
                    person
                    for person in record.persons
                    if _identity_of(person.name) == want
                ),
                None,
            )
            if own is not None and own.name.casefold() not in seen_person:
                seen_person.add(own.name.casefold())
                person_facts.append(_fact_for(own, record, document.document_url))

        for edge in record.edges:
            if edge.kind == "parent-child":
                parent_identity = _identity_of(edge.anchor)
                child_identity = _identity_of(edge.relative)
                if parent_identity is None or child_identity is None:
                    continue
                if parent_identity == child_identity:
                    continue
                if want not in (parent_identity, child_identity):
                    continue
                keep(
                    CandidateFact(
                        format=WAR_FORMAT,
                        kind="parent-child",
                        role="parent",
                        subject_name=edge.anchor,
                        relative_name=edge.relative,
                        document_url=document.document_url,
                        row_index=record.row_index,
                        evidence_snippet=record.raw_line,
                        subject_birth_year=_year_int(edge.anchor_birth_date),
                        subject_birth_place=edge.anchor_birth_place,
                        relative_birth_year=_year_int(edge.relative_birth_date),
                        relative_birth_place=edge.relative_birth_place,
                    )
                )
            elif edge.kind == "marriage":
                anchor_identity = _identity_of(edge.anchor)
                relative_identity = _identity_of(edge.relative)
                if anchor_identity is None or relative_identity is None:
                    continue
                if anchor_identity == relative_identity:
                    continue
                if want not in (anchor_identity, relative_identity):
                    continue
                first, second = sorted(
                    (edge.anchor, edge.relative),
                    key=lambda name: (name.casefold(), name),
                )
                keep(
                    CandidateFact(
                        format=WAR_FORMAT,
                        kind="marriage",
                        role="spouse",
                        subject_name=first,
                        relative_name=second,
                        document_url=document.document_url,
                        row_index=record.row_index,
                        evidence_snippet=record.raw_line,
                        marriage_year=_year_int(edge.event_date),
                    )
                )

    return WarResult(
        person_facts=tuple(person_facts),
        candidates=tuple(candidates),
        layout=document.layout,
        refusal_reason=document.refusal_reason,
        record_count=len(document.records),
    )


__all__ = [
    "NOTE_PARENT_GIVEN_NAME_ONLY",
    "PARSER_VERSION",
    "PERSON_FACT_LAYOUTS",
    "REFUSAL_WAR_AMBIGUOUS",
    "REFUSAL_WAR_COLUMNS",
    "REFUSAL_WAR_LAYOUT",
    "REFUSAL_WAR_SECTIONS",
    "WAR_FORMAT",
    "WarDetection",
    "WarDocument",
    "WarEdge",
    "WarLayout",
    "WarPerson",
    "WarRecord",
    "WarRefusal",
    "WarResult",
    "detect_war_layout",
    "is_war_document",
    "parse_birth_records",
    "parse_execution_records",
    "parse_index_records",
    "parse_marriage_records",
    "parse_war_document",
    "project_war_document",
    "records_as_parsed",
]
