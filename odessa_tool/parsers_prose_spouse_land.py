"""The PROSE, SPOUSE and LAND layouts with a persons-and-edges grammar (M071/S02).

``docs/vital_record_formats.md`` section 1 measured three of the unparsed
families whose rows still state a person and, sometimes, a relationship:

* **PROSE** -- 61 documents the survey could not match to a table header.
  It is not one format: ~15 genuinely prose documents plus a tail of tables
  whose header the sniffer missed.  The part that has a grammar is the
  **line-anchored narrative row**: a line beginning with a ``Surname, Given``
  name followed by the record's own notes, e.g. an obituary index row

      Mustermann, Karl - 12 Aug 1888 - 3 Mar 1956, age 67, sp. Mueller, Anna

  or a cemetery listing row

      Weber, Johann: 1897/1916, son of Kessler, Sterbweiderich and Vogt, Christiana

  The anchor name makes the row a statement about one person.  The relation
  phrases in the same line state edges: ``son of``/``daughter of``/``child
  of`` (parent-child), ``wife of``/``husband of``/``married``/``sp.`` /
  ``widow of``/``widower of`` (marriage).  The phrase vocabulary is
  **reused** from :data:`odessa_tool.extraction.PATTERNS` where that module
  owns it; this layout adds only the abbreviations the obituary notes use
  (``sp.``, ``dau.``, ``bro.``, ``sis.``) and ``child of``, which the prose
  patterns do not carry.  A sibling phrase has no review-gate kind
  (``candidate_facts.CANDIDATE_KINDS`` is spouse/parent-child/marriage), so
  the sibling is recorded as a person mention only -- never as an edge the
  gate cannot classify.
* **SPOUSE** -- 9 documents, "one person + one named spouse" (survey
  section 1).  Its columnar grammar already has one home:
  :func:`odessa_tool.non_bessarabian._parse_spouse_records` (M055/S02).  This
  module **reuses that implementation** (lazily, so the import graph stays
  acyclic) instead of copying it, and lifts each record into the
  persons-and-edges view.
* **LAND** -- 2 documents, "one land parcel" per row, e.g.
  ``land/nodak/link/adams-nd.txt``::

      Last, First Name          Twp   Rge  Section(s)

      Mustermann, Karl          149N  88W  36

  One person per parcel row and no relationship column at all: the record
  states the person and their parcel (kept verbatim on
  :attr:`PSLRecord.parcel`) and proposes no edge.

What a record emits
-------------------
Every :class:`PSLRecord` carries :attr:`PSLRecord.persons` (the identities
the row states, with only the data the same row states for them) and
:attr:`PSLRecord.edges` (the relationships it states).  That is the parsers'
whole output: persons and edges, never a graph mutation.

Relationship edges are **review-gated** (D208).  ``SPOUSE`` and ``PROSE``
rows state relationships, so :func:`project_psl_document` projects them into
:class:`~odessa_tool.candidate_facts.CandidateFact` rows.  A ``PROSE`` row's
own dates are never read as vitals (an obituary's death date is not a birth
date, and the survey measures these notes as unstructured), so the layout
contributes zero person facts -- the candidate's verbatim row is the honest
carrier.  A ``LAND`` row names a person but states no vital event; its only
subject-relative projection is a name-mention
:class:`~odessa_tool.extraction.PersonFact` (no dates, ever invented) when
the row names the crawl subject.

INV-03 at parse time
--------------------
``sanity.py``'s contract is that a check only fires when the row states
enough data to be positive something is wrong, and that a failed check
rejects the **edge**, never the person.  Every edge built here runs through
the same chronological gates the crawl uses
(:func:`sanity.check_parent_child`, :func:`sanity.check_marriage`,
:func:`sanity.check_spouse_sex`) plus the structural self-edge rule, before
it is attached to a record:

* a rejected edge is dropped from :attr:`PSLRecord.edges` and its reason is
  recorded in :attr:`PSLRecord.notes` (the record's own wording -- it is
  never logged, and the per-document DEBUG line carries counts only);
* every person the row named stays in :attr:`PSLRecord.persons`, so a
  reviewer still sees them and the crawl still gets their fact;
* the graph-level topology gate (``PersonGraph.check_structural_integrity``)
  is applied later, when an accepted candidate is folded into the graph by
  ``crawl.apply_accepted_candidates`` -- a parser holds no graph and must
  not invent one to gate against.

No dates are parsed out of a PROSE row, so a PROSE parent-child/marriage
edge carries no birth data and the chronological gates can only fire on the
one-identity self-edge rule.  That is deliberate: the survey measures the
notes as prose, and reading ``1897/1916`` as either a birth or a death date
would be a guess.  SPOUSE keeps the birth data its column home reads, so its
marriage candidates carry the anchor side's stated birth year/place.

Detection and the registry
---------------------------
Content sniffing only; the URL never selects a layout.

* A **LAND** header is a columnar line carrying both ``Twp`` (township) and
  ``Section`` (plus a name label) -- the three real headers are ``Name``,
  ``Last, First Name`` and ``Last Name, First``.  The registry today refuses
  these documents as ``UNKNOWN``/``conflicting-headers`` (their front matter
  carries a second header-like line), so S06 must consult
  :func:`detect_psl_layout` **before** that refusal, exactly as the glueckbm
  and kobbess signatures are consulted today.
* A **SPOUSE** document is the registry's own ``SPOUSE`` classification
  (delegated to ``non_bessarabian.detect_document_format_details``), so the
  header grammar can never drift from the parser it hands the document to.
* A **PROSE** document is the registry's ``PROSE`` bucket (text with no
  columnar header) that additionally states at least
  :data:`_MIN_PROSE_ROWS` narrative rows.  The floor is the all-or-nothing
  contract the other parsers set: fewer rows is not a narrative index, it is
  front matter or a format this module cannot read.

Fail-closed refusals (document-deterministic, therefore cacheable):

* ``psl-layout-unreadable`` -- the document is not one of the three layouts
  this module reads (including the registry's other families and a PROSE
  bucket with no narrative rows);
* ``psl-layout-ambiguous`` -- one header claims both LAND's parcel columns
  and SPOUSE's spouse column, so the row kind would be a guess;
* ``prose-layout-unreadable`` -- the text is the registry's PROSE bucket but
  does not state the narrative-row grammar (fewer than five anchored rows);
* ``spouse-columns-unreliable`` -- the SPOUSE grammar's own refusal, passed
  through unchanged from its one home;
* ``land-columns-unreliable`` -- the LAND row's name or parcel bands could
  not be established (or no row states a nameable person);
* ``land-sections-unreliable`` -- the document states a second row grammar (a
  repeated LAND header, or a standalone dashed section rule), so the row
  boundary would be a guess.

Wiring (S06 owns it)
--------------------
Nothing here is wired into detection or the crawl by this module.  The four
pieces, in this order:

1. **Detection claims LAND before the registry's ``conflicting-headers``
   refusal**, and claims PROSE-with-narrative-rows ahead of the generic
   PROSE fallback.  Delegate those two decisions to
   :func:`detect_psl_layout` instead of re-deriving them.
2. **A format-dispatching parser** turns :func:`parse_psl_document`'s
   refusals into ``ParsingRefusal(reason)`` and its records into
   ``ParsedRecord`` rows via :func:`records_as_parsed`.
3. **The projection dispatches per format.**  ``_project_records`` must route
   SPOUSE and PROSE rows to :func:`project_psl_document` (the SPOUSE branch
   may keep its current implementation: this module's projection reproduces
   its ``kind="spouse"`` candidates exactly).  The generic ``ParsedRecord``
   projection would turn a PROSE ``parent-child`` record into a graph
   ``ParentChildFact`` -- a relationship edge before review -- so the branch
   is load-bearing, not cosmetic.
4. **Bump ``non_bessarabian.PARSER_VERSION``.**  PROSE documents are cached
   today as ``PROSE`` with no parser and no records, and LAND documents as
   ``UNKNOWN``/``conflicting-headers``; a cache hit returns the cached
   classification without re-sniffing, so the bump is what lets the new
   detection and parsers ever see them.  SPOUSE needs no bump (its records
   are already cached under the existing parser), but the version bump
   covers it harmlessly.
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
#: cache keys on that value, and PROSE/LAND documents are cached today under
#: an earlier classification (see the module docstring's wiring step 4).
PARSER_VERSION = "1"

#: ``CandidateFact.format`` carries the DocumentFormat value as a plain
#: string (D200 keeps candidate_facts stdlib-only), so the module names its
#: own bucket values rather than importing the enum from ``non_bessarabian``.
PROSE_FORMAT = "PROSE"
SPOUSE_FORMAT = "SPOUSE"
LAND_FORMAT = "LAND"

#: The bucket-level refusal: this module cannot read the document.
REFUSAL_PSL_LAYOUT = "psl-layout-unreadable"
#: One header claims both LAND's parcel columns and SPOUSE's spouse column.
REFUSAL_PSL_AMBIGUOUS = "psl-layout-ambiguous"
#: The registry's PROSE bucket, but no line-anchored narrative row grammar.
REFUSAL_PROSE_LAYOUT = "prose-layout-unreadable"
#: The SPOUSE grammar's own refusal, spelled identically to
#: ``non_bessarabian.REFUSAL_SPOUSE_COLUMNS`` so a cached refusal keeps its
#: meaning when the dispatch moves here.
REFUSAL_SPOUSE_COLUMNS = "spouse-columns-unreliable"
#: The LAND row's name/parcel bands could not be established, or no row
#: states a nameable person (the all-or-nothing floor the other parsers set).
REFUSAL_LAND_COLUMNS = "land-columns-unreliable"
#: The LAND document states a second row grammar (a repeated header or a
#: standalone dashed section rule), so the row boundary would be a guess.
REFUSAL_LAND_SECTIONS = "land-sections-unreliable"

#: The fewest narrative rows a PROSE document must state before its
#: line-anchored grammar is trusted.  Mirrors ``registers._MIN_DATA_ROWS``
#: and ``parsers_otherh._MIN_KOBBESS_ROWS``: five rows are what makes the
#: shape evidence of a grammar rather than coincidence.
_MIN_PROSE_ROWS = 5

#: A name token: capitalized start, no whitespace.  Identical in intent to
#: ``extraction._NAME_GROUP``'s single-word class, but names are validated
#: through that module's ``_looks_like_name`` / ``split_full_name`` before
#: they become a person, so nothing is repaired here.
_NAME_TOKEN = r"[A-ZÀ-Ý][\wÀ-ÿ'’.\-]+"
#: A full name in either form the corpus prints.  ``Surname, Given [Middle]``
#: is the row-anchor form; ``Given [Middle] Surname`` is the form the
#: obituary notes print for relatives (``sp. Mueller, Anna`` and
#: ``sp. Anna Mueller`` both occur).
_NAME_CAPTURE = (
    rf"(?:{_NAME_TOKEN},\s*{_NAME_TOKEN}(?:\s+{_NAME_TOKEN})?"
    rf"|{_NAME_TOKEN}(?:\s+{_NAME_TOKEN}){{1,2}})"
)

#: The PROSE row anchor: ``Surname, Given`` at line start, ended by one of the
#: punctuation delimiters the corpus actually prints (a date follows a dash,
#: period, colon or comma).  Requiring the delimiter is what keeps a month
#: name from being swallowed into the person's name.
_PROSE_ANCHOR_RE = re.compile(
    rf"^(?P<name>{_NAME_TOKEN},\s*{_NAME_TOKEN}(?:\s+{_NAME_TOKEN}){{0,3}})"
    r"(?=\s*(?:[.:;,()\[\]]|[-–—]|\s{2,}|$))"
)

#: Cheap "this remainder is narrative, not a bare name" test used by
#: detection.  The full relation grammar runs only on lines that passed.
_PROSE_CONTENT_RE = re.compile(
    r"\d|\b(?:son|daughter|child|wife|husband|married|brother|sister|"
    r"widow|widower|sp|dau|bro|sis)\b",
    re.IGNORECASE,
)

#: A standalone dashed section rule (the same shape the OTHERH layouts
#: refuse): a line opening with two or more dashes.
_SECTION_RULE_RE = re.compile(r"^-{2,}\s*\S")

#: ``extraction.PATTERNS`` names this layout reads, each mapped to
#: ``(edge kind or None, relation word, the anchor's stated sex)``.
#:
#: The phrase itself stays in one home (``extraction.PATTERNS``); the map
#: says which of those phrases is a statement about the row's anchor.  The
#: structured ``label_*`` patterns and the ``de_geb``/``de_verh`` self aliases
#: are deliberately absent: those are family-sheet cells, not narrative
#: sentences, and a self alias is not a relationship.  A sibling phrase has
#: no ``CandidateFact`` kind, so it is a person mention only.
_PROSE_PATTERN_EDGES: dict[str, tuple[str | None, str, str | None]] = {
    "en_son_of": ("parent-child", "son", "M"),
    "en_daughter_of": ("parent-child", "daughter", "F"),
    "de_sohn_des": ("parent-child", "son", "M"),
    "de_tochter_der": ("parent-child", "daughter", "F"),
    "en_wife_of": ("marriage", "wife", "F"),
    "en_husband_of": ("marriage", "husband", "M"),
    "en_married": ("marriage", "spouse", None),
    "de_ehefrau": ("marriage", "wife", "F"),
    "de_ehemann": ("marriage", "husband", "M"),
    "en_brother_of": (None, "brother", "M"),
    "en_sister_of": (None, "sister", "F"),
    "de_bruder_von": (None, "brother", "M"),
    "de_schwester_von": (None, "sister", "F"),
}

#: The abbreviations and one full phrase the obituary/cemetery notes use that
#: ``extraction.PATTERNS`` does not own.  ``m.`` is deliberately absent: the
#: same files print it for months and days ("84 yr & 5 m."), so it never
#: states a marriage.  ``widow``/``widower`` are read only in their explicit
#: ``of <name>`` form.
#:
#: The keyword alternatives are case-insensitive through scoped ``(?i:...)``
#: groups, never a module-level ``re.IGNORECASE``: that flag would also make
#: ``_NAME_CAPTURE``'s capitalised-start class match lowercase words, and a
#: capture like ``Weber, Johann and`` would swallow the conjunction.
_EXTRA_RELATION_RE = re.compile(
    rf"\b(?:(?P<child>(?i:child))\s+(?i:of)"
    rf"|(?P<widow>(?i:widower)|(?i:widow))\s+(?i:of)"
    rf"|(?P<sp>(?i:sp))\.\s*"
    rf"|(?P<dau>(?i:dau))\.\s*(?i:of)"
    rf"|(?P<bro>(?i:bro)|(?i:sis))\.\s*(?i:of))\s*"
    r"(?:\(\d\)\s*)?"
    rf"(?P<name>{_NAME_CAPTURE})",
)

#: What each extra phrase states: ``(edge kind or None, relation word,
#: anchor sex)``.  Role words are direction-free ("parent", "spouse",
#: "sibling") because these phrases label the relative, never a column.
_EXTRA_RELATION_KINDS: dict[str, tuple[str | None, str, str | None]] = {
    "child": ("parent-child", "child", None),
    "widow": ("marriage", "spouse", "F"),
    "widower": ("marriage", "spouse", "M"),
    "sp": ("marriage", "spouse", None),
    "dau": ("parent-child", "daughter", "F"),
    "bro": (None, "brother", "M"),
    "sis": (None, "sister", "F"),
}

#: A second parent in ``son of A and B`` / ``child of A and B``.
_AND_NAME_RE = re.compile(rf"\s+and\s+(?P<name>{_NAME_CAPTURE})")

#: A comma-form extension for ``extraction``'s captures: its ``_NAME_GROUP``
#: has no comma in the class, so a real ``son of Kessler, Sterbweiderich`` captures
#: the surname only.  The given half is re-attached here, verbatim.
_COMMA_GIVEN_RE = re.compile(rf"\s*,\s*(?P<given>{_NAME_TOKEN})")


class PSLFormat(str, Enum):
    """The layouts this module has a grammar for."""

    PROSE = "PROSE"
    SPOUSE = "SPOUSE"
    LAND = "LAND"


class PSLRefusal(Exception):
    """A document-deterministic refusal, mirroring ``ParsingRefusal``.

    The reason names a property of the document, so the same bytes always
    refuse the same way and the answer is cacheable.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


# ---------------------------------------------------------------------------
# The persons-and-edges row model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PSLPerson:
    """One identity a row states, with the data the same row states for it.

    ``role`` is the document's own label for the cell when it has one
    (``"person"``, ``"husband"``, ``"wife"``) and a direction-free relation
    label otherwise (``"parent"``, ``"spouse"``, ``"sibling"``) -- never
    inferred from the name.  ``sex`` is likewise the row's own statement
    (D-14): a labelled Husband/Wife column or an explicit ``son``/``daughter``
    / ``wife``/``husband`` word states it; a name never does.  ``birth_date``
    keeps the cell verbatim; ``None`` means "the parser did not read it",
    never that the source was blank.
    """

    name: str
    role: str
    sex: str | None = None
    birth_date: str | None = None
    birth_place: str | None = None


@dataclass(frozen=True)
class PSLEdge:
    """One relationship a row states, anchored on one of its endpoints.

    ``kind`` is ``"parent-child"`` or ``"marriage"``.  For a parent-child edge
    ``anchor`` is the parent the row names and ``relative`` is the child (the
    row's own anchor person for the PROSE grammar); for a marriage
    ``anchor``/``relative`` are the two spouses in the document's own order
    (``role="spouse"`` is direction-free, exactly as the review-gate
    vocabulary requires).  Each side's stated data travels with the edge so
    the gates and the review candidate can judge both endpoints without
    re-reading the row; absence stays ``None``.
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
class PSLRecord:
    """One record as the layout states it: persons, edges and provenance.

    ``kind`` summarizes what the row stated: ``"parent-child"`` if it
    proposed at least one parent-child edge, ``"marriage"`` if it proposed a
    marriage, ``"person"`` if it stated no relationship (a LAND parcel row is
    always this).  ``raw_line`` is the record's own verbatim source line --
    the record's honest evidence granularity.  ``notes`` holds the INV-03
    rejection reasons for edges this record proposed and the gates refused;
    the persons stay regardless.  A note quotes the record's own names (the
    record already carries them); it is never written to a log line.

    ``parcel`` carries the LAND row's verbatim ``(township, range, section)``
    cells -- the reason that row is in the index.  It is ``None`` for every
    other layout; the three cells are never joined or repaired.
    """

    row_index: int
    raw_line: str
    kind: str
    persons: tuple[PSLPerson, ...] = ()
    edges: tuple[PSLEdge, ...] = ()
    notes: tuple[str, ...] = ()
    parcel: tuple[str, str, str] | None = None


@dataclass(frozen=True)
class PSLDetection:
    """A content-sniffed answer: the layout, where its header sits, why not."""

    format: PSLFormat | None
    header_line_index: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class PSLDocument:
    """A parsed document: its layout, records and cache-relevant provenance."""

    format: PSLFormat | None
    parser_version: str = PARSER_VERSION
    records: tuple[PSLRecord, ...] = ()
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


def _land_header(low: str) -> bool:
    """Does this columnar line state the LAND parcel header?

    The survey's family is "land/plat index"; its three real headers all
    name a person column plus a township, a range and a section.  Requiring
    all four is what keeps a bare "Section" column in an unrelated table out
    of this layout.
    """
    has_range = "rge" in low or "range" in low
    has_name = "name" in low or "last" in low
    has_section = "section" in low
    return "twp" in low and has_range and has_section and has_name


def _spouse_header(low: str) -> bool:
    """Does this columnar line state the SPOUSE spouse column?"""
    return "spouse" in low


def detect_psl_layout(text: str | None) -> PSLDetection:
    """Classify a document into one of the layouts read here.

    Content only: the URL never selects a layout.  The scan is bounded by
    ``non_bessarabian._HEADER_SCAN_LINES`` because every document in these
    families puts its header in its front matter.

    LAND is checked before SPOUSE so a parcel index that happens to print a
    "spouse" note cannot be read as the spouse table; a header carrying both
    signatures is ``psl-layout-ambiguous`` rather than a guess.  SPOUSE is
    the registry's own classification.  PROSE is the registry's ``PROSE``
    bucket with at least :data:`_MIN_PROSE_ROWS` narrative rows; a text-only
    document with fewer is the front matter of something this module cannot
    read and refuses by name.
    """
    from .non_bessarabian import (
        _HEADER_SCAN_LINES,
        _is_columnar_line,
        DocumentFormat,
        detect_document_format_details,
    )

    if not text or not text.strip():
        return PSLDetection(format=None, reason="empty-document")

    lines = text.splitlines()
    scan = lines[:_HEADER_SCAN_LINES]
    land_headers: list[int] = []
    spouse_headers: list[int] = []
    for index, line in enumerate(scan):
        if not _is_columnar_line(line):
            continue
        low = line.lower()
        if _land_header(low):
            land_headers.append(index)
        if _spouse_header(low):
            spouse_headers.append(index)

    if land_headers and spouse_headers:
        return PSLDetection(format=None, reason=REFUSAL_PSL_AMBIGUOUS)
    if land_headers:
        return PSLDetection(
            format=PSLFormat.LAND, header_line_index=land_headers[0]
        )

    details = detect_document_format_details(text)
    if details.format is DocumentFormat.SPOUSE:
        return PSLDetection(
            format=PSLFormat.SPOUSE, header_line_index=details.header_line_index
        )

    if details.format is DocumentFormat.PROSE:
        row_lines = [
            index
            for index, line in enumerate(lines)
            if _prose_row_parts(line) is not None
        ]
        if len(row_lines) >= _MIN_PROSE_ROWS:
            return PSLDetection(
                format=PSLFormat.PROSE, header_line_index=row_lines[0]
            )
        return PSLDetection(format=None, reason=REFUSAL_PROSE_LAYOUT)

    return PSLDetection(format=None, reason=REFUSAL_PSL_LAYOUT)


def is_psl_document(text: str | None) -> bool:
    """Does this document belong to one of the layouts read here?"""
    return detect_psl_layout(text).format is not None


# ---------------------------------------------------------------------------
# Shared cell helpers
# ---------------------------------------------------------------------------


def _clean_cell(cell: str | None) -> str:
    """A cell with runs of whitespace collapsed and the ends trimmed."""
    return " ".join((cell or "").split())


def _usable_name(name: str | None, *, require_comma: bool) -> bool:
    """Is this a name two identity parts can be read from?

    Reuses ``extraction._looks_like_name`` (capitalised start, no digits, no
    runs of spaces, a bounded word count) and ``split_full_name``: an endpoint
    that cannot become a node is not a claim.  Nothing is repaired and no two
    spellings are compared (INV-02).  ``require_comma`` is the row-anchor rule
    -- a narrative row's own person is always printed ``Surname, Given`` --
    while a relative may be printed in either order.
    """
    from .extraction import _looks_like_name, split_full_name

    cleaned = _clean_cell(name)
    if not cleaned or not _looks_like_name(cleaned):
        return False
    if require_comma and "," not in cleaned:
        return False
    given, surname = split_full_name(cleaned)
    return bool(given and surname)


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


def _year_int(date: str | None) -> int | None:
    """A stated date's four-digit year as a candidate's ``int``, or ``None``."""
    if not date:
        return None
    match = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", date)
    return int(match.group(1)) if match else None


_variant_table_cache = None


# ---------------------------------------------------------------------------
# PROSE: the line-anchored narrative row
# ---------------------------------------------------------------------------


def _prose_row_parts(line: str) -> tuple[str, str] | None:
    """One narrative row's (anchor name, narrative remainder), or ``None``.

    The anchor is a ``Surname, Given`` name at line start, ended by one of
    the punctuation delimiters the corpus prints before the row's dates.  The
    remainder must state narrative content -- a digit or a relation word --
    so an index of bare names is not read as this layout.
    """
    match = _PROSE_ANCHOR_RE.match(line)
    if not match:
        return None
    name = _clean_cell(match.group("name"))
    if not _usable_name(name, require_comma=True):
        return None
    rest = line[match.end():]
    if not _PROSE_CONTENT_RE.search(rest):
        return None
    return name, rest


def _relation_patterns() -> tuple[tuple[re.Pattern[str], str | None, str, str | None], ...]:
    """The ``extraction.PATTERNS`` this grammar reuses, selected once.

    Imported lazily: ``extraction`` imports ``graph`` and is the crawl's own
    module, and ``non_bessarabian`` may import this module at module scope
    once S06 wires it.  Lazily reading the pattern objects (not recompiling
    their regexes) is what makes the phrase vocabulary have one home.
    """
    global _relation_pattern_cache
    if _relation_pattern_cache is None:
        from .extraction import PATTERNS

        selected: list[tuple[re.Pattern[str], str | None, str, str | None]] = []
        for pattern in PATTERNS:
            mapping = _PROSE_PATTERN_EDGES.get(pattern.name)
            if mapping is None:
                continue
            kind, word, anchor_sex = mapping
            selected.append((pattern.regex, kind, word, anchor_sex))
        _relation_pattern_cache = tuple(selected)
    return _relation_pattern_cache


_relation_pattern_cache = None


def _captured_name(
    text: str, match: re.Match[str], group: str | int = 1
) -> tuple[str | None, int]:
    """One captured name and the offset just past it.

    ``extraction``'s ``_NAME_GROUP`` stops at a comma, so the corpus's real
    ``son of Kessler, Sterbweiderich`` yields ``Kessler`` alone.  The given half
    immediately after the capture is appended verbatim; nothing is parsed or
    repaired.  The result must be a two-part name to become a person.  The
    returned offset is past the *extended* name, which is where a following
    `` and <second parent>`` begins -- the raw match end sits before the
    comma and would miss it.
    """
    raw = match.group(group)
    if not raw:
        return None, match.end()
    end = match.end()
    comma = _COMMA_GIVEN_RE.match(text[end:])
    if comma is not None:
        raw = f"{raw}, {comma.group('given')}"
        end += comma.end()
    name = _clean_cell(raw)
    if not _usable_name(name, require_comma=False):
        return None, end
    return name, end


def _and_second_name(text: str, end: int) -> str | None:
    """The second parent in ``son of A and B``, or ``None``."""
    second = _AND_NAME_RE.match(text[end:])
    if second is None:
        return None
    name = _clean_cell(second.group("name"))
    return name if _usable_name(name, require_comma=False) else None


def _relation_proposals(
    rest: str,
) -> list[tuple[str | None, str, str | None, list[str], str | None]]:
    """Every relation phrase in one row's remainder.

    Returns ``(edge kind or None, relation word, anchor sex, names, role)``
    tuples.  A parent-child phrase contributes one name (or two for
    ``A and B``); a marriage phrase one name; a sibling phrase one name and no
    edge kind.  ``role`` is the *relative* person's direction-free label
    ("parent", "spouse", "sibling").
    """
    proposals: list[tuple[str | None, str, str | None, list[str], str | None]] = []
    for regex, kind, word, anchor_sex in _relation_patterns():
        for match in regex.finditer(rest):
            name, end = _captured_name(rest, match)
            if name is None:
                continue
            names = [name]
            if kind == "parent-child":
                second = _and_second_name(rest, end)
                if second is not None:
                    names.append(second)
            role = (
                "parent"
                if kind == "parent-child"
                else "spouse"
                if kind == "marriage"
                else "sibling"
            )
            proposals.append((kind, word, anchor_sex, names, role))

    for match in _EXTRA_RELATION_RE.finditer(rest):
        group = (
            "child"
            if match.group("child")
            else match.group("widow").lower()
            if match.group("widow")
            else "sp"
            if match.group("sp")
            else "dau"
            if match.group("dau")
            else "bro"
        )
        kind, word, anchor_sex = _EXTRA_RELATION_KINDS[group]
        name, end = _captured_name(rest, match, group="name")
        if name is None:
            continue
        names = [name]
        if group == "child":
            second = _and_second_name(rest, end)
            if second is not None:
                names.append(second)
        role = (
            "parent"
            if kind == "parent-child"
            else "spouse"
            if kind == "marriage"
            else "sibling"
        )
        proposals.append((kind, word, anchor_sex, names, role))
    return proposals


def _dedupe_edges(edges: Sequence[PSLEdge]) -> list[PSLEdge]:
    """Drop repeated identical proposals from one row (phrase overlap)."""
    seen: set[tuple] = set()
    kept: list[PSLEdge] = []
    for edge in edges:
        key = (edge.kind, edge.role, edge.anchor, edge.relative)
        if key in seen:
            continue
        seen.add(key)
        kept.append(edge)
    return kept


def parse_prose_records(text: str) -> tuple[PSLRecord, ...]:
    """Read a narrative index into persons-and-edges records.

    Each record is one line whose anchor is a ``Surname, Given`` name.  The
    anchor is the row's own person; every relation phrase in the remainder
    states an edge about that anchor:

    * ``son of``/``daughter of``/``child of``/``dau. of`` -> parent-child,
      anchored on the parent (one edge per named parent, so ``A and B``
      states two);
    * ``wife of``/``husband of``/``married``/``sp.``/``widow of``/
      ``widower of`` -> marriage, direction-free;
    * ``brother of``/``sister of``/``bro. of``/``sis. of`` -> a sibling person
      mention and **no edge**: the review vocabulary has no sibling kind, and
      inventing one would queue a claim the gate cannot classify.

    No date is parsed, so no edge carries birth data; the row's verbatim text
    stays the evidence.  The gates run before the record is returned: a pair
    whose two cells resolve to one identity drops the edge and records a
    note while keeping every person the row named.

    Fail closed: a text the detection does not classify as PROSE refuses with
    ``psl-layout-unreadable``; detection itself guarantees the narrative-row
    floor, so an empty record set means the parser and detection have
    drifted and refuses with ``prose-layout-unreadable`` rather than emitting
    a half-read document.
    """
    detection = detect_psl_layout(text)
    if detection.format is not PSLFormat.PROSE:
        raise PSLRefusal(REFUSAL_PSL_LAYOUT)

    records: list[PSLRecord] = []
    for index, line in enumerate(text.splitlines()):
        parts = _prose_row_parts(line)
        if parts is None:
            continue
        anchor, rest = parts
        proposals = _relation_proposals(rest)

        person_names: list[tuple[str, str]] = [(anchor, "person")]
        anchor_sex_statements: set[str] = set()
        proposed_edges: list[PSLEdge] = []
        for kind, _word, anchor_sex, names, role in proposals:
            if anchor_sex is not None:
                anchor_sex_statements.add(anchor_sex)
            for name in names:
                person_names.append((name, role))
                if kind is None:
                    # A sibling phrase: the person is recorded, the edge is
                    # not (no CandidateFact kind covers it).
                    continue
                if kind == "parent-child":
                    proposed_edges.append(
                        PSLEdge(
                            kind="parent-child",
                            role=role,
                            anchor=name,
                            relative=anchor,
                        )
                    )
                elif kind == "marriage":
                    proposed_edges.append(
                        PSLEdge(
                            kind="marriage",
                            role="spouse",
                            anchor=anchor,
                            relative=name,
                        )
                    )

        # The anchor's sex is stated only by the row's own relation word(s);
        # two phrases disagreeing is no statement, never a guess.
        anchor_sex = (
            next(iter(anchor_sex_statements))
            if len(anchor_sex_statements) == 1
            else None
        )
        persons: list[PSLPerson] = []
        seen_names: set[str] = set()
        for name, role in person_names:
            key = name.casefold()
            if key in seen_names:
                continue
            seen_names.add(key)
            persons.append(
                PSLPerson(
                    name=name,
                    role="person" if name == anchor else role,
                    sex=anchor_sex if name == anchor else None,
                )
            )

        proposed_edges = _dedupe_edges(proposed_edges)
        edges, notes = _apply_gates(tuple(persons), proposed_edges, index)
        proposed_kinds = {edge.kind for edge in proposed_edges}
        kind = (
            "parent-child"
            if "parent-child" in proposed_kinds
            else "marriage"
            if "marriage" in proposed_kinds
            else "person"
        )
        records.append(
            PSLRecord(
                row_index=index,
                raw_line=line.rstrip(),
                kind=kind,
                persons=tuple(persons),
                edges=edges,
                notes=notes,
            )
        )

    if not records:
        raise PSLRefusal(REFUSAL_PROSE_LAYOUT)
    # Per-document observability, names never included: the counts say how
    # much the grammar read; the verbatim rows stay in the document for a
    # human.
    logger.debug(
        "prose: %d record(s), %d edge(s) kept",
        len(records),
        sum(len(record.edges) for record in records),
    )
    return tuple(records)


# ---------------------------------------------------------------------------
# INV-03 gates
# ---------------------------------------------------------------------------


def _person_for_gate(
    name: str,
    index: int,
    *,
    birth_date: str | None,
    birth_place: str | None,
    sex: str | None,
):
    """A throwaway ``Person`` node for the chronological gates.

    The gate helpers take ``Person`` objects, but a parser must not mint a
    graph node: this node exists only for the duration of one check and is
    never handed to a ``PersonGraph``.  ``id`` is positional and therefore
    local -- it never reaches an export or a candidate id.
    """
    from .models import Person

    given, surname = _split_name(name)
    return Person(
        id=f"psl-gate-{index}",
        primary_given=given,
        primary_surname=surname,
        sex=sex,
        birth_year=_year_int(birth_date),
        birth_place=birth_place,
    )


def _gate_parent_child(edge: PSLEdge, index: int) -> str | None:
    """The INV-03 rejection reason for one parent-child edge, or ``None``.

    The self-edge rule fires first: a row whose two cells resolve to one
    identity states no relationship a reviewer could accept.  Then the same
    chronological check the crawl uses, which only fires when both sides'
    years are known -- absence of evidence is never treated as evidence of a
    bad edge.
    """
    from .sanity import check_parent_child

    parent_identity = _identity_of(edge.anchor)
    child_identity = _identity_of(edge.relative)
    if parent_identity is not None and parent_identity == child_identity:
        return "psl-parent-child-endpoints-are-one-identity"

    parent = _person_for_gate(
        edge.anchor,
        index,
        birth_date=edge.anchor_birth_date,
        birth_place=edge.anchor_birth_place,
        sex=edge.anchor_sex,
    )
    child = _person_for_gate(
        edge.relative,
        index,
        birth_date=edge.relative_birth_date,
        birth_place=edge.relative_birth_place,
        sex=edge.relative_sex,
    )
    violation = check_parent_child(parent, child)
    if violation is None:
        return None
    return f"psl-parent-child-chronology: {violation.reason}"


def _gate_marriage(edge: PSLEdge, index: int) -> str | None:
    """The INV-03 rejection reason for one marriage edge, or ``None``.

    Same shape as the parent-child gate: one identity on both sides states no
    marriage, then ``sanity.check_spouse_sex`` and ``sanity.check_marriage``
    run against the data the row states.  A couple whose row states no
    marriage year passes ``check_marriage`` by construction -- ``None`` is
    "not read", not "implausible".
    """
    from .sanity import check_marriage, check_spouse_sex

    anchor_identity = _identity_of(edge.anchor)
    relative_identity = _identity_of(edge.relative)
    if anchor_identity is not None and anchor_identity == relative_identity:
        return "psl-marriage-endpoints-are-one-identity"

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
        return f"psl-marriage-sex: {violation.reason}"
    violation = check_marriage(anchor, relative, _year_int(edge.event_date))
    if violation is not None:
        return f"psl-marriage-chronology: {violation.reason}"
    return None


def _apply_gates(
    persons: Sequence[PSLPerson],
    edges: Sequence[PSLEdge],
    row_index: int,
) -> tuple[tuple[PSLEdge, ...], tuple[str, ...]]:
    """Run every proposed edge through the INV-03 gates.

    Returns the surviving edges and one note per rejected edge.  A rejection
    never removes a person: the caller keeps ``persons`` verbatim, which is
    INV-03's "a failed check rejects the edge, never the person".
    """
    kept: list[PSLEdge] = []
    notes: list[str] = []
    for offset, edge in enumerate(edges):
        index = row_index * 10 + offset
        if edge.kind == "parent-child":
            reason = _gate_parent_child(edge, index)
        elif edge.kind == "marriage":
            reason = _gate_marriage(edge, index)
        else:  # pragma: no cover - the parsers only build the two kinds
            reason = f"psl-unknown-edge-kind: {edge.kind}"
        if reason is None:
            kept.append(edge)
        else:
            notes.append(reason)
    return tuple(kept), tuple(notes)


# ---------------------------------------------------------------------------
# SPOUSE: the name + spouse column, lifted from its one home
# ---------------------------------------------------------------------------


def _role_sex(role: str | None) -> str | None:
    """The sex a labelled role column states, or ``None`` (D-14)."""
    if role == "husband":
        return "M"
    if role == "wife":
        return "F"
    return None


def parse_spouse_records(text: str) -> tuple[PSLRecord, ...]:
    """Lift the SPOUSE household index into persons-and-edges records.

    The column grammar (the hybrid splitter's bands, the birth bands, the
    all-or-nothing refusal) is **not re-implemented here**: it stays in
    :func:`non_bessarabian._parse_spouse_records`, which M055/S02 landed and
    docs section 1 measures.  This function reuses it (lazily, so the import
    graph stays acyclic) and lifts each record:

    * the row's own person carries its role label (``person``, ``husband``,
      ``wife``) and, from that label, its stated sex; its birth date/place
      are the row's own cells;
    * a row with a spouse cell states a marriage: one direction-free edge
      anchored on the row's own person, each side's stated data kept (the
      spouse column states none of its own);
    * a row whose spouse cell is blank states a person and no edge -- absence
      is honest, never borrowed from a neighbour.

    Refusals propagate with the grammar's own reason, so the refusal
    vocabulary is unchanged by this view.  The gates run before the record is
    returned; a rejected edge becomes a note and the person survives.
    """
    from .non_bessarabian import ParsingRefusal, _parse_spouse_records

    try:
        parsed_records = tuple(_parse_spouse_records(text))
    except ParsingRefusal as exc:
        raise PSLRefusal(exc.reason) from None

    records: list[PSLRecord] = []
    for parsed in parsed_records:
        if not parsed.name:
            continue
        anchor = PSLPerson(
            name=parsed.name,
            role=parsed.role or "person",
            sex=_role_sex(parsed.role),
            birth_date=parsed.birth_date,
            birth_place=parsed.birth_place,
        )
        if not parsed.spouse:
            records.append(
                PSLRecord(
                    row_index=parsed.row_index,
                    raw_line=parsed.raw_line,
                    kind="person",
                    persons=(anchor,),
                )
            )
            continue
        spouse = PSLPerson(name=parsed.spouse, role="spouse")
        # A row whose two cells resolve to the same verbatim name states one
        # person, not two; the gate still sees both endpoints of the claim.
        persons = (
            (anchor,)
            if spouse.name.casefold() == anchor.name.casefold()
            else (anchor, spouse)
        )
        edge = PSLEdge(
            kind="marriage",
            role="spouse",
            anchor=anchor.name,
            relative=spouse.name,
            anchor_birth_date=anchor.birth_date,
            anchor_birth_place=anchor.birth_place,
            anchor_sex=anchor.sex,
        )
        edges, notes = _apply_gates(persons, (edge,), parsed.row_index)
        records.append(
            PSLRecord(
                row_index=parsed.row_index,
                raw_line=parsed.raw_line,
                kind="marriage",
                persons=persons,
                edges=edges,
                notes=notes,
            )
        )
    return tuple(records)


# ---------------------------------------------------------------------------
# LAND: the land/plat index
# ---------------------------------------------------------------------------


def _land_band_roles(labels: Sequence[str]) -> dict[str, int] | None:
    """Map the LAND header's bands onto the cells a row needs.

    Labels are matched rather than positions: the hybrid splitter snaps
    header offsets onto data gutters, so two adjacent header words can
    arrive in one band and a label can straddle a real cut.  A name band and
    all three parcel bands are required; two of any makes which endpoint is
    which ambiguous and refuses.
    """
    roles: dict[str, int] = {}

    def claim(role: str, index: int) -> bool:
        if role in roles:
            return False
        roles[role] = index
        return True

    for index, label in enumerate(labels):
        low = label.lower()
        if re.search(r"\btwp\b|\btownship\b", low):
            if not claim("twp", index):
                return None
        elif re.search(r"\brge\b|\brange\b", low):
            if not claim("rge", index):
                return None
        elif "section" in low:
            if not claim("section", index):
                return None
        elif re.search(r"\bname\b|\blast\b", low):
            if not claim("name", index):
                return None
    if not {"name", "twp", "rge", "section"} <= roles.keys():
        return None
    return roles


def _land_band(fields: Sequence[str], roles: dict[str, int], role: str) -> str:
    """One row's cell for ``role``, or "" when the band is absent."""
    index = roles.get(role)
    if index is None or index >= len(fields):
        return ""
    return fields[index].strip()


def parse_land_records(text: str) -> tuple[PSLRecord, ...]:
    """Read a land/plat index into persons-and-edges records.

    Each row states one person and one parcel.  The column geometry comes
    from the same hybrid splitter the other fixed-width parsers use
    (``registers._column_cuts``): its row predicate (``Surname, Given`` at
    column 0) is exactly this layout's row shape, and the data-derived
    gutters absorb the header's right-aligned ``Twp``/``Rge`` labels.  The
    row's name and its three parcel cells are kept verbatim; no edge is
    proposed because the document states no relationship at all.

    Fail closed on the document, skip only the record.  A repeated LAND
    header or a standalone dashed section rule refuses as
    ``land-sections-unreliable`` -- the document states a second row grammar
    whose boundary this parser cannot establish.  A header whose bands do
    not line up, a name band that comes back empty, a row with no parcel
    cell, or a table with no readable person at all refuses as
    ``land-columns-unreliable`` (the all-or-nothing floor every parser here
    sets).

    ``row_index`` is the data row's zero-based index inside the table body,
    so it is stable across re-parses; ``raw_line`` is the verbatim row.
    """
    from .registers import _column_cuts, _cut, _data_rows

    detection = detect_psl_layout(text)
    if detection.format is not PSLFormat.LAND or detection.header_line_index is None:
        raise PSLRefusal(REFUSAL_PSL_LAYOUT)

    lines = text.splitlines()
    header = lines[detection.header_line_index]
    body = lines[detection.header_line_index + 1:]

    normalised_header = " ".join(header.split())
    for raw in body:
        stripped = raw.strip()
        if not stripped:
            continue
        if _SECTION_RULE_RE.match(stripped):
            raise PSLRefusal(REFUSAL_LAND_SECTIONS)
        if (
            " ".join(stripped.split()) == normalised_header
            or _land_header(stripped.lower())
        ):
            raise PSLRefusal(REFUSAL_LAND_SECTIONS)

    established = _column_cuts(header, body)
    if established is None:
        raise PSLRefusal(REFUSAL_LAND_COLUMNS)
    cuts, labels = established
    roles = _land_band_roles(labels)
    if roles is None:
        raise PSLRefusal(REFUSAL_LAND_COLUMNS)

    records: list[PSLRecord] = []
    skipped = 0
    for row_index, raw in enumerate(_data_rows(body)):
        fields = _cut(raw, cuts)
        name = _land_band(fields, roles, "name")
        if not name:
            # The row has a name shape but the name band is empty: the cuts
            # do not line up with the data, so no cell of this row is trusted.
            raise PSLRefusal(REFUSAL_LAND_COLUMNS)
        if not _usable_name(name, require_comma=True):
            skipped += 1
            continue
        parcel = (
            _land_band(fields, roles, "twp"),
            _land_band(fields, roles, "rge"),
            _land_band(fields, roles, "section"),
        )
        if not any(parcel):
            # The row states a person but no parcel: the parcel bands were
            # not established (a name list is not this layout).
            raise PSLRefusal(REFUSAL_LAND_COLUMNS)
        records.append(
            PSLRecord(
                row_index=row_index,
                raw_line=raw.rstrip(),
                kind="person",
                persons=(PSLPerson(name=name, role="person"),),
                parcel=parcel,
            )
        )

    if not records:
        raise PSLRefusal(REFUSAL_LAND_COLUMNS)
    if skipped:
        logger.debug(
            "land: %d row(s) named nobody; %d record(s) kept",
            skipped,
            len(records),
        )
    return tuple(records)


# ---------------------------------------------------------------------------
# Document-level parsing
# ---------------------------------------------------------------------------


def parse_psl_document(text: str | None, url: str = "") -> PSLDocument:
    """Detect and parse one PROSE/SPOUSE/LAND document into persons and edges.

    ``url`` is provenance only; it never selects a layout.  Every failure path
    returns an empty record set with a named refusal:

    * detection's own reasons (``empty-document``, ``psl-layout-ambiguous``,
      ``psl-layout-unreadable``, ``prose-layout-unreadable``);
    * the layout parser's reasons (see the module docstring).

    A layout parser that raises anything else is a broken parser, and a
    ``parser-error`` refusal keeps a half-emitted record set from ever being
    trusted -- the same fail-closed contract ``non_bessarabian.parse_document``
    applies to the formats registered there.
    """
    detection = detect_psl_layout(text)
    if detection.format is None:
        return PSLDocument(
            format=None,
            records=(),
            refusal_reason=detection.reason or REFUSAL_PSL_LAYOUT,
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    parser = (
        parse_prose_records
        if detection.format is PSLFormat.PROSE
        else parse_spouse_records
        if detection.format is PSLFormat.SPOUSE
        else parse_land_records
    )
    try:
        records = tuple(parser(text or ""))
    except PSLRefusal as exc:
        logger.debug(
            "psl parser refused: layout=%s url=%s reason=%s",
            detection.format.value,
            url,
            exc.reason,
        )
        return PSLDocument(
            format=detection.format,
            records=(),
            refusal_reason=exc.reason,
            header_line_index=detection.header_line_index,
            document_url=url,
        )
    except Exception as exc:  # fail closed: a broken parser is a refusal
        logger.warning(
            "psl parser failed: layout=%s url=%s error=%s",
            detection.format.value,
            url,
            type(exc).__name__,
        )
        return PSLDocument(
            format=detection.format,
            records=(),
            refusal_reason="parser-error",
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    return PSLDocument(
        format=detection.format,
        records=records,
        refusal_reason=None,
        header_line_index=detection.header_line_index,
        document_url=url,
    )


def records_as_parsed(document: PSLDocument):
    """The document's records in the format-neutral ``ParsedRecord`` shape.

    The registry's seam consumes ``non_bessarabian.ParsedRecord`` rows; this
    adapter lets S06 hand these layouts to it without a second row model.  It
    is a **records-only** conversion and it cannot express a PROSE row that
    states several relationships (one record, several edges), so the
    projection must be dispatched to :func:`project_psl_document` rather than
    routed through the generic ``_project_records`` branches -- a PROSE
    parent-child row would otherwise become a graph ``ParentChildFact``
    before review.

    * SPOUSE -> one row per record, ``kind="spouse"`` when it names a spouse;
    * PROSE -> one row per edge (``kind="parent-child"`` with the parent as
      ``name`` and the row's own person as ``child``; ``kind="marriage"`` with
      the two endpoints), or one ``kind="person"`` row when it states none;
    * LAND -> one ``kind="person"`` row per parcel row.
    """
    from .non_bessarabian import ParsedRecord

    records: list[ParsedRecord] = []
    for record in document.records:
        if document.format is PSLFormat.SPOUSE:
            anchor = record.persons[0]
            spouse = record.persons[1] if len(record.persons) > 1 else None
            records.append(
                ParsedRecord(
                    row_index=record.row_index,
                    raw_line=record.raw_line,
                    role=anchor.role,
                    kind="spouse" if spouse is not None else "person",
                    name=anchor.name,
                    sex=anchor.sex,
                    birth_date=anchor.birth_date,
                    birth_place=anchor.birth_place,
                    spouse=spouse.name if spouse is not None else None,
                )
            )
        elif document.format is PSLFormat.LAND:
            anchor = record.persons[0]
            records.append(
                ParsedRecord(
                    row_index=record.row_index,
                    raw_line=record.raw_line,
                    role="person",
                    kind="person",
                    name=anchor.name,
                )
            )
        else:
            anchor = record.persons[0]
            if not record.edges:
                records.append(
                    ParsedRecord(
                        row_index=record.row_index,
                        raw_line=record.raw_line,
                        role="person",
                        kind="person",
                        name=anchor.name,
                    )
                )
                continue
            for edge in record.edges:
                if edge.kind == "parent-child":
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
                else:
                    records.append(
                        ParsedRecord(
                            row_index=record.row_index,
                            raw_line=record.raw_line,
                            role="spouse",
                            kind="marriage",
                            name=edge.anchor,
                            spouse=edge.relative,
                        )
                    )
    return tuple(records)


# ---------------------------------------------------------------------------
# Subject-relative projection: persons into facts, edges into review candidates
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PSLResult:
    """The subject-relative projection of one parsed document.

    ``person_facts`` are facts about the crawl subject (INV-01: a record that
    names somebody else is that person's statement, and their own visit Siedkamp
    read it).  ``candidates`` are the relationship claims the document makes
    about the subject, behind the review gate.  ``format``/``refusal_reason``
    are the per-document observability record.
    """

    person_facts: tuple = ()
    candidates: tuple[CandidateFact, ...] = ()
    format: PSLFormat | None = None
    refusal_reason: str | None = None
    record_count: int = 0


def project_psl_document(
    document: PSLDocument,
    subject_given: str,
    subject_surname: str,
) -> PSLResult:
    """Project a parsed document into subject-relative facts/edges.

    INV-01 is exact: only a record that names the crawl subject emits
    anything, and only the claim that includes them.

    * **PROSE** contributes candidates only.  A parent-child claim is
      anchored on the parent the row names (``role="parent"``); a marriage
      claim stores its two endpoints sorted (case-insensitive, verbatim) with
      ``role="spouse"``, so the same couple stated from either spouse's row
      is one stable candidate id (D201).  No date is read, so every birth/
      marriage field stays ``None`` -- a name-only claim, never a guess.
    * **SPOUSE** reproduces the existing M055 candidate shape: one
      ``kind="spouse"`` candidate per row whose *own* person is the subject,
      carrying that person's stated birth data, and **no person facts** (the
      relationship format is review-gated; the candidate is the honest
      carrier).  Unlike the pre-M071 projection, the claim is read from the
      record's surviving (gated) edges, so a row asserting the subject is
      their own spouse is withheld with a note rather than queued.  A row
      whose spouse cell names the subject is the other person's statement and
      its role label is theirs, so it emits nothing -- the same choice
      ``_project_spouse_candidates`` makes.
    * **LAND** contributes one name-mention ``PersonFact`` when the row names
      the subject: the document states that person and their parcel, and no
      vital event at all, so the fact carries no dates, no place and no sex
      (the parcel stays in the record's evidence).  Nothing is invented to
      fill the empty fields.

    Candidates are deduplicated by :func:`candidate_stable_id`, so a document
    that repeats one claim still yields one reviewable candidate.
    """
    result = PSLResult(
        format=document.format,
        refusal_reason=document.refusal_reason,
        record_count=len(document.records),
    )
    if not document.records:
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

    from .extraction import PersonFact

    for record in document.records:
        subject_person = next(
            (
                person
                for person in record.persons
                if _identity_of(person.name) == want
            ),
            None,
        )
        if subject_person is None:
            continue

        if document.format is PSLFormat.LAND:
            # One name-mention fact per distinct name: two parcels in one
            # document are two rows of provenance for the same statement
            # ("this index names them"), not two people.
            if subject_person.name.casefold() in seen_person:
                continue
            seen_person.add(subject_person.name.casefold())
            person_facts.append(
                PersonFact(
                    raw_name=subject_person.name,
                    is_subject=True,
                    document_url=document.document_url,
                    evidence={"name": record.raw_line},
                )
            )
            continue

        if document.format is PSLFormat.SPOUSE:
            anchor = record.persons[0]
            if _identity_of(anchor.name) != want:
                continue
            spouse = next(
                (person for person in record.persons if person.role == "spouse"),
                None,
            )
            if spouse is None or not record.edges:
                continue
            keep(
                CandidateFact(
                    format=SPOUSE_FORMAT,
                    kind="spouse",
                    role=anchor.role,
                    subject_name=anchor.name,
                    relative_name=spouse.name,
                    document_url=document.document_url,
                    row_index=record.row_index,
                    evidence_snippet=record.raw_line,
                    subject_birth_year=_year_int(anchor.birth_date),
                    subject_birth_place=anchor.birth_place,
                )
            )
            continue

        # PROSE: candidates only, from the surviving (gated) edges.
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
                        format=PROSE_FORMAT,
                        kind="parent-child",
                        role=edge.role,
                        subject_name=edge.anchor,
                        relative_name=edge.relative,
                        document_url=document.document_url,
                        row_index=record.row_index,
                        evidence_snippet=record.raw_line,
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
                        format=PROSE_FORMAT,
                        kind="marriage",
                        role="spouse",
                        subject_name=first,
                        relative_name=second,
                        document_url=document.document_url,
                        row_index=record.row_index,
                        evidence_snippet=record.raw_line,
                    )
                )

    return PSLResult(
        person_facts=tuple(person_facts),
        candidates=tuple(candidates),
        format=document.format,
        refusal_reason=document.refusal_reason,
        record_count=len(document.records),
    )


__all__ = [
    "PSLDocument",
    "PSLDetection",
    "PSLEdge",
    "PSLFormat",
    "PSLPerson",
    "PSLRecord",
    "PSLRefusal",
    "PSLResult",
    "LAND_FORMAT",
    "PARSER_VERSION",
    "PROSE_FORMAT",
    "REFUSAL_LAND_COLUMNS",
    "REFUSAL_LAND_SECTIONS",
    "REFUSAL_PROSE_LAYOUT",
    "REFUSAL_PSL_AMBIGUOUS",
    "REFUSAL_PSL_LAYOUT",
    "REFUSAL_SPOUSE_COLUMNS",
    "SPOUSE_FORMAT",
    "detect_psl_layout",
    "is_psl_document",
    "parse_land_records",
    "parse_prose_records",
    "parse_psl_document",
    "parse_spouse_records",
    "project_psl_document",
    "records_as_parsed",
]
