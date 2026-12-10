"""Content-sniffed registry for the non-Bessarabian document formats.

``docs/vital_record_formats.md`` measured the corpus: roughly four of every
five documents the crawl pays a rate-limited request for are read and
discarded.  The documents that are *parsed* today are the Koblenz family
group sheets (``extraction.py``) and the three Bessarabian register families
(``registers.py``).  Everything else -- EWZ resettlement indexes, GEDLIST
sigil lists, cemetery listings, spouse columns, the ``oo`` village family
lists, and a long tail of one-off headers -- is fetched, read, and dropped.

This module is the shared seam for changing that without changing today's
output:

* :class:`DocumentFormat` names the layout family; :func:`detect_document_format`
  classifies a document **from its own content only**, never from its URL.
* :class:`ParsedRecord` / :class:`ParsedDocument` are the format-neutral row
  model a future parser fills in.  A field left as ``None`` means "the parser
  did not read it", never "the source was blank" -- absence is honest.
* :func:`parse_document` dispatches through :data:`_PARSERS`.  The EWZ
  resettlement index, the GEDLIST sigil list and the CEM cemetery listing are
  the families that yield subject-relative birth/death (and burial) person
  facts; the SPOUSE household index, the RENZ village family list and the
  glueckbm parent-and-couple index are registered too but are
  **candidates-only** (see below); every other recognised format refuses with
  a named code and emits nothing.  The one ``OTHERH`` layout with a grammar
  is the glueckbm parent-and-couple index
  (:func:`_parse_glueckbm_records`): its rows state either a child with two
  parents or a couple flagged by a literal ``--- marriage ---`` sentinel in
  the child band, so the parser reads two role vocabularies from one header
  without inferring which row is which.
* No relationship family ever becomes a graph fact.  Their parsers' records
  carry a ``spouse`` cell and (glueckbm) father/mother cells, which the
  generic projection would otherwise turn into ``MarriageFact`` /
  ``ParentChildFact`` rows -- relationship edges taken before any human
  reviewed them.  :func:`_project_records` therefore gates on the format and
  projects :class:`~odessa_tool.candidate_facts.CandidateFact` rows instead:
  one per SPOUSE row that names the crawl subject (role label, both endpoint
  names, the stated birth data), one per RENZ couple that names the subject
  on either side (both names sorted, the stated marriage year/place), and one
  per stated glueckbm pair -- ``kind="parent-child"`` parent-anchored with
  the father/mother label and the child's stated birth data
  (``kind="marriage"`` for a couple row) -- plus the document URL, the row
  index and the verbatim evidence.  Candidates are persisted only when the
  caller hands the seam a
  :class:`~odessa_tool.candidate_facts.CandidateStore`; with no store (the
  production crawl in this slice) they are computed, counted in the
  per-document DEBUG line -- total and per kind -- and dropped.  Nothing
  reaches the graph until the review gate accepts a candidate (M055/S05).
* :func:`non_bessarabian_candidates` is the one call ``extract_relatives``
  makes.  A format without a registered parser returns an empty
  :class:`NonBessarabianResult`, which is what keeps a default crawl
  byte-identical.
* :func:`parse_document_cached` is the parse path the seam uses.  Parsed
  records are memoised in a bounded in-process LRU and, when a cache
  directory is configured, in one JSON file per document under
  ``<cache_dir>/parsed_documents/``.  The key is
  ``(document_url, parser_version, sha256(document_text))`` and the entry
  stores provenance plus records -- never the source text, which the
  response cache already owns.

Fail-closed is the whole design.  Detection refuses (``UNKNOWN`` plus a
specific reason code) rather than guessing when:

* the document is empty (``empty-document``);
* one header line names two different layout families (``ambiguous-header``);
* two header lines disagree, or one layout appears more than once -- a
  section compilation whose sections share geometry but not semantics
  (``conflicting-headers``);
* a header names one member of a known role pair without the other, or names
  a role family with no name column (``missing-roles``).

A document with text but no recognisable table is ``PROSE``; a table whose
header matches no known signature is ``OTHERH``.  Neither is a refusal: they
are the survey's own buckets.  The glueckbm header is claimed as ``OTHERH``
explicitly (its three role labels are the signature), so that one bucket
layout reaches a parser instead of the ``missing-roles`` refusal it used to
collect -- and a document carrying a second section's header beside it is
refused as ``conflicting-headers`` rather than read as one grammar.

The URL is carried through ``ParsedDocument`` for logging and cache identity
only.  It never selects a format -- the survey measured URL dispatch to be
unreliable everywhere except two near-pure directories, and a wrong guess
would silently run the wrong parser.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass, field, fields
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterable, Sequence

# Cycle-free by D200: candidate_facts imports no odessa_tool module, so the
# parsers can import the candidate model here without a circular import.
from .candidate_facts import CandidateFact, candidate_stable_id

logger = logging.getLogger("odessa")

#: Parser-version stamp for the records this module produces.  Bump it when a
#: registered parser changes what a record means (field mapping, row
#: selection, kind derivation) **or when detection changes which format a
#: document is classified as** -- the parsed-document cache keys on it, so a
#: bump invalidates every entry without touching the response cache.
#:
#: 2 -- M055/S03 broadened RENZ detection to the real Renz-compilation shape
#: (a standalone ``oo`` / ``-1-oo`` couple marker on its own line, as well as
#: the inline ``A, B oo C, D`` row).  Those documents were cached as ``PROSE``
#: under version 1, and a cache hit returns the cached classification without
#: re-sniffing, so the bump is what lets the new detection (and the RENZ
#: parser behind it) ever see them.
#: 3 -- M055/S04 recognises the glueckbm index's FATHER / MOTHER / CHILD
#: header as ``OTHERH`` instead of refusing it as ``missing-roles``.  Those
#: documents were cached under version 2 with a cacheable ``missing-roles``
#: refusal, so without the bump a warm cache would keep the classification
#: (and the parser) from ever seeing them.
#: 4 -- M071/S06 wires the four M071 parser modules into detection and the
#: dispatch table: SHIP and LAND are new formats, WAR is a marker-gated
#: family the registry previously classified as SPOUSE / REG-FM / OTHERH /
#: conflicting-headers, PROSE gains a parser where none existed, the GEDLIST
#: parser is replaced by the deeper one, and kobbess tables leave the
#: ``missing-roles`` refusal for ``OTHERH``.  Every document in those families
#: carries an old classification in a warm cache, so the bump is what lets
#: 5 -- M082/S03 registers the CHRONICLE narrative-index parser.  Detection
#: already claimed those documents as ``CHRONICLE`` under version 4 (S01), but
#: no parser existed, so each one carries a cacheable ``no-parser-registered``
#: refusal in a warm cache.  The bump is what lets the parser (and its
#: projection) ever see them.
PARSER_VERSION = "5"

#: How far into a document the column header is looked for.
_HEADER_SCAN_LINES = 60

#: How far into a document the GEDLIST legend is looked for.
_GEDLIST_SCAN_LINES = 20

#: The GEDLIST legend line every document in that family carries.  Detection
#: requires both halves on one line.
_GEDLIST_LEGEND = ("* = Born", "+ = Died")

#: A columnar header starts at column 0 with at least this many runs of two
#: or more spaces (the survey's own sniffer: four or more columns).
_MIN_COLUMN_GAPS = 3

#: At least this many non-blank lines must follow a candidate header before
#: the line is trusted as a table header rather than a prose line that
#: happens to be wide.
_MIN_TABLE_ROWS = 2

#: How many ``oo`` couple rows make a document a RENZ village family list.
_RENZ_MIN_ROWS = 3

#: Column-label tokens that name the record's person.  A known role family
#: without one of these cannot be parsed (which column is the person?), so it
#: is refused as ``missing-roles`` rather than silently classified.
_NAME_LABEL_TOKENS = ("last", "first", "name", "surname", "given")

#: CEM is a cemetery/burial listing: at least two of these words must appear
#: in the header.  One alone ("Lot", "Section") is common in unrelated
#: tables, so the threshold is deliberately two.
_CEM_TOKEN_RE = re.compile(
    r"\b(?:cemetery|burial|grave|interment|lot|section|plot|row)\b",
    re.IGNORECASE,
)
#: The inline couple row the survey's sniffing rule names: two
#: ``Surname, Given`` names around the ``oo`` marriage sigil on one line.
_RENZ_ROW_RE = re.compile(r"\S,\s.*\boo\b\s.*?,\s")

#: The real Renz-compilation shape's couple marker: ``oo`` alone on its own
#: (indented) line, with an optional marriage ordinal for a second or third
#: marriage (``-1-oo``, ``-2-oo``) and an optional stated marriage date/place
#: tail.  The two names live on the lines around it, not on it.
_RENZ_MARKER_RE = re.compile(r"^\s*(?:-\d+-)?oo\b(?P<tail>.*)$")

#: A couple row written inline, names on both sides of the sigil.  Detection
#: keeps the narrower ``_RENZ_ROW_RE`` (the survey's own rule); the parser
#: accepts any two name-shaped sides of an inline ``oo`` so a document that
#: detection already called RENZ is never refused over comma style.
_RENZ_INLINE_RE = re.compile(r"^(?P<left>\S.*?)\s+\boo\b\s+(?P<right>\S.*?)\s*$")

#: The ascii rule/filler line between family blocks (``. . . . . .``): a run
#: of dots/dashes/stars only.  Ignored, never parsed; a lone ``.`` is filler
#: too, so a block is never broken by the drawing's own tail.
_RENZ_FILLER_RE = re.compile(r"^[\s.\-\u2013\u2014_*]+$")

#: A surname-section marker (``-AHLBERG-``): starts a new section, so the
#: previous section's last subject is not carried across into it.
_RENZ_SECTION_RE = re.compile(r"^\s*-\S+-\s*$")

#: Characters that never occur in a person-name line but do occur in a
#: compilation's prose front matter (dates, publisher notes, addresses).  A
#: candidate subject/spouse line carrying one is not a name, so the parser
#: refuses rather than attributing a couple to a sentence.  Name-position
#: punctuation the real files do carry is deliberately allowed: middle
#: initials (``Karl J. Dornfeld``), hyphenated surnames, the ``?``
#: unknown-given marker, parenthesised known-as names and the one bracketed
#: alternative spelling (``Dina [Contradinka] Karendranko``).
_RENZ_NAME_REJECT_CHARS = frozenset("0123456789:;,@{}'\"\\|&+=<>!*#$%^~`")

_YEAR_RE = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")

#: A line that is exactly one year (a compilation's per-person year line).
_RENZ_YEAR_LINE_RE = re.compile(r"^(?:1[5-9]\d\d|20\d\d)\??$")

#: The glueckbm index's three role bands.  Its header reads
#: ``FATHER (GROOM)   MOTHER (BRIDE)   CHILD (MARRIAGE)``: the parenthesised
#: alternates name the same three cells' roles in a marriage row, which is
#: what lets one column geometry carry two row semantics without guessing.
_GLUECKBM_ROLE_WORDS = ("father", "mother", "child")

#: Words a column-header line of this family (or a neighbouring table's
#: header) carries.  A columnar line with at least two of them is another
#: section's header, not one of the index's wide data rows -- the
#: detection-side half of the multi-section refusal.
_GLUECKBM_HEADER_WORDS = _GLUECKBM_ROLE_WORDS + (
    "date",
    "place",
    "source",
    "groom",
    "bride",
)

#: The literal child-cell sentinel a marriage row carries instead of a child's
#: name (``--- marriage ---``).  Tolerant of the dash count, spacing and case
#: the corpus's own spelling varies by; a cell that only *looks* like a marker
#: is refused, never read as a child named "marriage".
_GLUECKBM_MARRIAGE_SENTINEL_RE = re.compile(
    r"^-{2,}\s*marriage\s*-{2,}$", re.IGNORECASE
)

#: A standalone dashed rule: a section boundary when it carries a word, a
#: plain divider when it is dashes only.
_GLUECKBM_SECTION_RULE_RE = re.compile(r"^-{2,}\s*\S")


class DocumentFormat(str, Enum):
    """A document's layout family, as content-sniffed from the document."""

    REG_FM = "REG-FM"
    MARR = "MARR"
    REG_P = "REG-P"
    EWZ = "EWZ"
    GEDLIST = "GEDLIST"
    CEM = "CEM"
    SPOUSE = "SPOUSE"
    RENZ = "RENZ"
    OTHERH = "OTHERH"
    PROSE = "PROSE"
    LAND = "LAND"
    WAR = "WAR"
    SHIP = "SHIP"
    CHRONICLE = "CHRONICLE"
    UNKNOWN = "UNKNOWN"


# Refusal reason codes.  A detection refusal and a parse refusal share one
# vocabulary so a DEBUG line from either layer names the same condition.
REFUSAL_EMPTY_DOCUMENT = "empty-document"
REFUSAL_AMBIGUOUS_HEADER = "ambiguous-header"
REFUSAL_CONFLICTING_HEADERS = "conflicting-headers"
REFUSAL_MISSING_ROLES = "missing-roles"
REFUSAL_NO_PARSER = "no-parser-registered"
REFUSAL_PARSER_ERROR = "parser-error"
#: The document's fixed-width columns could not be established with
#: confidence -- a parser refusal, not a registry state.
REFUSAL_EWZ_COLUMNS = "ewz-columns-unreliable"
#: A GEDLIST row's ``*``/``+`` sigils could not be segmented into clean
#: sigil/value pairs -- a parser refusal, not a registry state.
REFUSAL_GEDLIST_SIGILS = "gedlist-sigils-unreliable"
#: The CEM cemetery listing's fixed-width columns could not be established
#: with confidence -- a parser refusal, not a registry state.
REFUSAL_CEM_COLUMNS = "cem-columns-unreliable"
#: The SPOUSE household index's fixed-width columns could not be established
#: with confidence -- a parser refusal, not a registry state.
REFUSAL_SPOUSE_COLUMNS = "spouse-columns-unreliable"
#: The RENZ village family list's couple blocks could not be established with
#: confidence -- a marker with no name line before it, a marker with no spouse
#: line after it, a line that is not a name -- a parser refusal, not a
#: registry state.
REFUSAL_RENZ_LAYOUT = "renz-layout-unreliable"
#: The document states fewer couple rows than ``_RENZ_MIN_ROWS``, so it is not
#: a village family list this parser may read.
REFUSAL_RENZ_TOO_FEW_ROWS = "renz-too-few-rows"
#: The OTHERH bucket's document is not the one layout this parser reads: the
#: bucket is ~25 one-off tables, and only the glueckbm index has a grammar here.
#: A bucket-level refusal, so an OTHERH document this parser cannot read is
#: named as such rather than mislabelled with the glueckbm grammar's own codes.
REFUSAL_OTHERH_LAYOUT = "otherh-layout-unreadable"
#: The glueckbm index's column bands could not be established (the hybrid
#: splitter failed, a role band is missing or duplicated, or no row stated a
#: readable relationship) -- a parser refusal, not a registry state.
REFUSAL_GLUECKBM_COLUMNS = "glueckbm-columns-unreliable"
#: The glueckbm index's row/section semantics could not be established: a
#: standalone section rule, a repeated section header, or a child cell that
#: looks like the marriage marker but is not one.  Guessing which section a
#: row belongs to would stamp the wrong event kind onto it.
REFUSAL_GLUECKBM_SECTIONS = "glueckbm-sections-unreliable"

#: Refusals that describe the *registry's* state rather than the document.
#: They are never cached: registering a parser later in the same process (or
#: fixing a broken one) must take effect on the next call, and the cache key
#: deliberately does not include the registry.
_UNCACHEABLE_REFUSALS = frozenset({REFUSAL_NO_PARSER, REFUSAL_PARSER_ERROR})


class ParsingRefusal(Exception):
    """A parser's named, document-deterministic refusal.

    Raised when a document was content-sniffed correctly but its own rows are
    not trustworthy enough to read (for EWZ: the fixed-width columns could not
    be established).  Unlike ``parser-error`` -- which describes a broken
    parser, hence process state -- this names a property of the document and
    is therefore cacheable: re-parsing the same bytes cannot change it.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class ParsedRecord:
    """One record row as a parser read it.

    Only fields the parser actually read are set; every other field stays
    ``None``.  ``raw_line`` is the source row the record came from, so a fact
    built from it can cite a verbatim evidence snippet.  ``role`` says what
    the row is about (``"person"`` unless a format needs otherwise), and
    ``kind`` names the record's event class (``"birth"``, ``"death"``,
    ``"marriage"``, ``"burial"``, ``"spouse"``, ...) when the document states
    one.  ``kind="spouse"`` marks a relationship statement: the SPOUSE seam
    turns such a record into a review candidate, never a graph edge.
    """

    row_index: int
    raw_line: str
    role: str = "person"
    kind: str | None = None
    name: str | None = None
    sex: str | None = None
    birth_date: str | None = None
    birth_place: str | None = None
    death_date: str | None = None
    death_place: str | None = None
    father: str | None = None
    mother: str | None = None
    spouse: str | None = None
    child: str | None = None
    #: The record's own event date/place when the record is about an event
    #: rather than a person (a marriage, a burial).  Kept separate from the
    #: birth/death fields so a parser cannot pass a marriage date off as a
    #: birth date.
    event_date: str | None = None
    event_place: str | None = None


@dataclass(frozen=True)
class ParsedDocument:
    """A document's parsed records plus the provenance the cache keys on."""

    format: DocumentFormat
    parser_version: str
    records: tuple[ParsedRecord, ...] = ()
    refusal_reason: str | None = None
    header_line_index: int | None = None
    document_url: str = ""


@dataclass(frozen=True)
class FormatDetection:
    """``detect_document_format_details``' answer: the format, where its
    header sits, and -- when the answer is ``UNKNOWN`` -- the named reason."""

    format: DocumentFormat
    header_line_index: int | None = None
    reason: str | None = None


# A parser reads a document's text and returns its records.  It may assume the
# format was already content-sniffed; it must not re-dispatch on the URL.
Parser = Callable[[str], Iterable[ParsedRecord]]

#: Format -> parser.  EWZ and GEDLIST are registered at the module bottom; an
#: unknown format is never dispatched anywhere.
_PARSERS: dict[DocumentFormat, Parser] = {}


def register_parser(format: DocumentFormat, parser: Parser) -> None:
    """Register ``parser`` for ``format`` (replacing any previous entry).

    ``UNKNOWN`` is not a format a parser can claim -- it is the absence of a
    classification -- so registering one is a programming error, not a
    runtime condition.
    """
    if format is DocumentFormat.UNKNOWN:
        raise ValueError("a parser cannot claim DocumentFormat.UNKNOWN")
    if not callable(parser):
        raise TypeError("parser must be callable")
    _PARSERS[format] = parser


def unregister_parser(format: DocumentFormat) -> None:
    """Remove a registered parser; a no-op when none is registered."""
    _PARSERS.pop(format, None)


def registered_formats() -> tuple[DocumentFormat, ...]:
    """The formats that currently have a parser, in declaration order."""
    return tuple(f for f in DocumentFormat if f in _PARSERS)


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def _is_columnar_line(line: str) -> bool:
    """Does this line have the shape of a fixed-width table header?

    Mirrors ``registers.is_columnar_register``'s geometry (column 0, at least
    three runs of two-or-more spaces) but does not require one of that
    function's Bessarabian-register keywords: CEM and SPOUSE headers need not
    contain one, and their own signatures are the evidence.
    """
    from .registers import _SHEET_LABEL_LINE_RE  # local: keeps import light

    if not line or line[0].isspace():
        return False
    if _SHEET_LABEL_LINE_RE.match(line):
        return False
    return len(re.findall(r" {2,}", line)) >= _MIN_COLUMN_GAPS


def _columnar_header_lines(lines: Sequence[str]) -> list[tuple[int, str]]:
    """Every column-0 table-header-shaped line in the scan window that has at
    least ``_MIN_TABLE_ROWS`` non-blank lines after it."""
    found: list[tuple[int, str]] = []
    for i, line in enumerate(lines[:_HEADER_SCAN_LINES]):
        if not _is_columnar_line(line):
            continue
        if sum(1 for nxt in lines[i + 1:] if nxt.strip()) < _MIN_TABLE_ROWS:
            continue
        found.append((i, line))
    return found


def _is_glueckbm_header(low: str) -> bool:
    """Does this (lower-cased) line state the glueckbm role triple?

    Detection's job here is only to claim the header: the parser re-checks
    the full six-band shape before reading a row, so a line that merely
    names the three roles is offered to that grammar rather than guessed at.
    """
    return all(word in low for word in _GLUECKBM_ROLE_WORDS)


def _looks_like_a_header_line(low: str) -> bool:
    """Is this columnar line a table header rather than one wide data row?

    The glueckbm index's data rows never carry two of the header's own
    words, so this is what tells a second section's header (or an appended
    table) apart from the rows detection must ignore.  Used only to confirm
    that a document with a glueckbm header has no other section's header.
    """
    return sum(1 for word in _GLUECKBM_HEADER_WORDS if word in low) >= 2


def _header_signature(
    low: str,
) -> tuple[set[DocumentFormat], bool, bool]:
    """Classify one header line's own column labels.

    Returns ``(complete_formats, ambiguous, missing_roles)``:

    * ``complete_formats`` -- families this single line fully identifies;
    * ``ambiguous`` -- the line identifies more than one family, so its
      columns cannot be one table's (refuse; do not pick one);
    * ``missing_roles`` -- the line names one member of a known role pair (or
      a role family with no name column) without completing it.  A header
      that merely looks like an unrecognised table is not in this set: that
      is ``OTHERH``'s business.
    """
    has_name = any(token in low for token in _NAME_LABEL_TOKENS)
    groom = "groom" in low
    bride = "bride" in low
    father = "father" in low
    mother = "mother" in low
    parents = bool(re.search(r"\bparents?\b", low))
    spouse = bool(re.search(r"\bspouse\b", low))
    film = "film" in low
    frame = "frame" in low
    birth = "birth" in low or "born" in low
    cem_tokens = set(_CEM_TOKEN_RE.findall(low))

    complete: set[DocumentFormat] = set()
    if groom and bride and has_name:
        complete.add(DocumentFormat.MARR)
    if father and mother and has_name:
        complete.add(DocumentFormat.REG_FM)
    if parents and not (father and mother) and has_name:
        complete.add(DocumentFormat.REG_P)
    if film and frame and birth and has_name:
        complete.add(DocumentFormat.EWZ)
    if spouse and has_name:
        complete.add(DocumentFormat.SPOUSE)
    if len(cem_tokens) >= 2 and has_name:
        complete.add(DocumentFormat.CEM)

    ambiguous = len(complete) > 1
    missing = False
    if not complete:
        if groom or bride:
            missing = True
        elif father or mother:
            missing = not parents
        elif parents:
            missing = True  # a "Parents" column with no name column
        elif film or frame:
            missing = True  # an EWZ header missing part of its signature
        elif spouse:
            missing = True  # a spouse column with no name column
        elif len(cem_tokens) >= 2:
            # A cemetery-listing header whose plot/cemetery columns carry no
            # name column has no person to attribute -- the same missing-role
            # case as the families above (M054/S03).
            missing = True
    return complete, ambiguous, missing


@lru_cache(maxsize=1024)
def _detect_registry_core_details(text: str | None) -> FormatDetection:
    """The register-family / bucket detection this module has always done.

    This is the registry's own answer, computed without consulting the M071
    satellite parser modules.  :func:`detect_document_format_details` wraps
    it with that consult; :func:`parsers_prose_spouse_land.detect_psl_layout`
    asks the registry for its SPOUSE / PROSE classification, so the wrapper
    must be able to answer with the core alone (see
    ``_SATELLITE_DETECTION_IN_PROGRESS``).

    Memoized on the document text only (D-01/D-02, never the URL): the crawl
    hands back the identical string object on every re-read, so the large key
    is hashed once, and the cache is bounded at the same 1024 as the sibling
    parse memos (D-06).  The re-entry guard does *not* live here -- it lives
    in the unmemoized wrapper :func:`detect_document_format_details`, which is
    impure (it reads the ``_SATELLITE_DETECTION_IN_PROGRESS`` ContextVar) and
    must keep routing nested calls to this core-only answer.
    """
    if not text or not text.strip():
        return FormatDetection(
            DocumentFormat.UNKNOWN, None, REFUSAL_EMPTY_DOCUMENT
        )

    lines = text.splitlines()

    legend_index: int | None = None
    for i, line in enumerate(lines[:_GEDLIST_SCAN_LINES]):
        if all(signature in line for signature in _GEDLIST_LEGEND):
            legend_index = i
            break

    rens_rows = [
        i
        for i, line in enumerate(lines[:_HEADER_SCAN_LINES])
        if _RENZ_ROW_RE.search(line) or _RENZ_MARKER_RE.match(line)
    ]

    columnar = _columnar_header_lines(lines)
    # The glueckbm index is the one OTHERH layout with a parser (registered by
    # the review-gate task).  Its header names FATHER, MOTHER and CHILD but no
    # generic name label, so the role-pair rule below would otherwise refuse
    # it as missing-roles -- the reason the survey's own sniffer missed it.
    glueckbm_headers = [
        i for i, line in columnar if _is_glueckbm_header(line.lower())
    ]

    matches: dict[DocumentFormat, list[int]] = {}
    ambiguous_index: int | None = None
    missing_index: int | None = None

    for i, line in columnar:
        complete, ambiguous, missing = _header_signature(line.lower())
        if ambiguous and ambiguous_index is None:
            ambiguous_index = i
        for fmt in complete:
            matches.setdefault(fmt, []).append(i)
        if missing and not complete and missing_index is None:
            missing_index = i

    if legend_index is not None:
        matches.setdefault(DocumentFormat.GEDLIST, []).append(legend_index)
    if len(rens_rows) >= _RENZ_MIN_ROWS:
        matches.setdefault(DocumentFormat.RENZ, []).append(rens_rows[0])

    if ambiguous_index is not None:
        return FormatDetection(
            DocumentFormat.UNKNOWN, ambiguous_index, REFUSAL_AMBIGUOUS_HEADER
        )

    if glueckbm_headers:
        # One header claims one row grammar.  A second glueckbm header, another
        # table's header or any known family's header in the same document is a
        # compilation whose section boundaries this parser cannot establish,
        # so detection refuses rather than reading the second section as the
        # first (the child-index document's own lesson).
        competing = [
            i
            for i, line in columnar
            if i not in glueckbm_headers
            and _looks_like_a_header_line(line.lower())
        ]
        if len(glueckbm_headers) > 1 or competing or matches:
            first = min(
                glueckbm_headers
                + competing
                + [index for indexes in matches.values() for index in indexes]
            )
            return FormatDetection(
                DocumentFormat.UNKNOWN, first, REFUSAL_CONFLICTING_HEADERS
            )
        return FormatDetection(DocumentFormat.OTHERH, glueckbm_headers[0])

    if len(matches) > 1:
        first = min(index for indexes in matches.values() for index in indexes)
        return FormatDetection(
            DocumentFormat.UNKNOWN, first, REFUSAL_CONFLICTING_HEADERS
        )

    if matches:
        (fmt, indexes), = matches.items()
        first = indexes[0]
        # A sigil list and a village list are row signatures, not headers;
        # every table family is one table per document.  A second header for
        # the same family is a multi-section compilation whose sections share
        # geometry but not semantics -- refuse rather than parse the second
        # section as the first.
        if fmt not in (DocumentFormat.GEDLIST, DocumentFormat.RENZ) and len(indexes) > 1:
            return FormatDetection(
                DocumentFormat.UNKNOWN, first, REFUSAL_CONFLICTING_HEADERS
            )
        return FormatDetection(fmt, first)

    if missing_index is not None:
        return FormatDetection(
            DocumentFormat.UNKNOWN, missing_index, REFUSAL_MISSING_ROLES
        )

    # A table with a header no signature claims is the survey's OTHERH bucket;
    # more than one such header is a compilation, refused above by the shape
    # rule below.
    if len(columnar) > 1:
        return FormatDetection(
            DocumentFormat.UNKNOWN, columnar[0][0], REFUSAL_CONFLICTING_HEADERS
        )
    if columnar:
        return FormatDetection(DocumentFormat.OTHERH, columnar[0][0])

    return FormatDetection(DocumentFormat.PROSE, None)


#: ``True`` while :func:`detect_document_format_details` is consulting a
#: satellite detector.  ``parsers_prose_spouse_land.detect_psl_layout``
#: classifies SPOUSE and PROSE by asking the registry, so a nested call must
#: receive the core answer instead of re-entering the satellite consult
#: (infinite recursion).  A ``ContextVar`` rather than a module flag keeps the
#: guard correct for a threaded caller.
_SATELLITE_DETECTION_IN_PROGRESS: ContextVar[bool] = ContextVar(
    "non_bessarabian_satellite_detection", default=False
)

#: Core classifications that a ship/emigration document currently falls into
#: (the survey's own measurement: the 44 Gedlist/Ship documents were split
#: between ``OTHERH``, ``PROSE``, ``SPOUSE`` and the two header refusals).  A
#: document of one of these core classes is offered to the ship detector; a
#: definitive register family is not, because its header is stronger evidence
#: than a title-word gate.
_SHIP_OVERRIDABLE_CORE = frozenset(
    {
        DocumentFormat.UNKNOWN,
        DocumentFormat.OTHERH,
        DocumentFormat.PROSE,
        DocumentFormat.SPOUSE,
    }
)

#: Core classifications a chronicle document currently falls into.  A
#: village-chronicle compilation is narrative text with no table, so the core
#: reads it as ``PROSE`` (or ``OTHERH``/``UNKNOWN`` at its edges); a
#: definitive register family keeps its stronger header evidence and is never
#: re-bucketed (R118).
_CHRONICLE_OVERRIDABLE_CORE = frozenset(
    {
        DocumentFormat.PROSE,
        DocumentFormat.OTHERH,
        DocumentFormat.UNKNOWN,
    }
)


@lru_cache(maxsize=1024)
def _detect_with_satellite_parsers(text: str | None) -> FormatDetection:
    """Core detection plus the M071 parser modules' content signatures.

    Order is load-bearing and follows the modules' own wiring notes:

    1. **EWZ wins over every satellite.**  The War Records category is 98 %
       the EWZ resettlement index, whose ``gest.`` death reading the registry's
       EWZ parser owns; the War detector deliberately leaves EWZ alone, but a
       document the registry already read as EWZ must never be re-bucketed.
    2. **SHIP**, before the registry's generic branches, and before WAR for the
       one real document both claim (a DAI index published under ``ships``).
       The core's own 20-line legend probe keeps GEDLIST: the deeper 400-line
       grammar is not registered for that format here (see the registration
       comment), so re-classifying a prefaced list as GEDLIST would only change
       the refusal a document already gets.
    3. **WAR**, marker-gated on the document's own collection words, before the
       register role-pair rules (a War marriage index is SPOUSE-shaped and a
       War birth index REG-FM-shaped).
    4. **CHRONICLE**, the village-chronicle narrative index whose rows are
       given-first ``Given Surname, born ...``.  It claims ahead of the core's
       generic ``PROSE`` fallback (the core has no comma-anchored row to read
       here), but only when the core landed in ``PROSE``/``OTHERH``/``UNKNOWN``
       -- never over a definitive register family (R118).  M082/S03 registers
       its parser (:func:`_parse_chronicle_records`), so a claimed document is
       read into review-gated records instead of refusing
       ``no-parser-registered``.
    5. **LAND**, whose parcel header (Twp + Rge + Section + a name column) is
       what the registry refuses today as ``conflicting-headers``.
    6. **kobbess**, the OTHERH layout whose husband header names one half of the
       role pair and is therefore refused as ``missing-roles`` today.

    Everything else keeps the core answer unchanged.

    Memoized on the document text only (D-01/D-02, never the URL), bounded at
    1024 like the sibling parse memos (D-06).  The crawl reaches this chain
    through two independent memoized paths (the non-Bessarabian seam and the
    PROSE gate), and this memo collapses both to one detection per distinct
    document.  It is safe to memoize because it is pure: the re-entry guard
    lives in the unmemoized wrapper :func:`detect_document_format_details`,
    which never enters this function while a satellite consult is in flight.
    """
    core = _detect_registry_core_details(text)
    if core.format is DocumentFormat.EWZ:
        return core

    from . import parsers_gedlist_ship as gedlist_ship

    ship_detection = gedlist_ship.detect_gedlist_ship_layout(text)
    if (
        ship_detection.layout is not None
        and ship_detection.layout is not gedlist_ship.GsLayout.GEDLIST
        and core.format in _SHIP_OVERRIDABLE_CORE
    ):
        return FormatDetection(
            DocumentFormat.SHIP, ship_detection.header_line_index
        )

    from . import parsers_war as war_records

    war_detection = war_records.detect_war_layout(text)
    if war_detection.layout is not None:
        return FormatDetection(
            DocumentFormat.WAR, war_detection.header_line_index
        )

    from . import parsers_chronicle as chronicle

    chronicle_detection = chronicle.detect_chronicle_layout(text)
    if (
        chronicle_detection.format is not None
        and core.format in _CHRONICLE_OVERRIDABLE_CORE
    ):
        return FormatDetection(
            DocumentFormat.CHRONICLE, chronicle_detection.header_line_index
        )

    from . import parsers_prose_spouse_land as psl

    psl_detection = psl.detect_psl_layout(text)
    if psl_detection.format is psl.PSLFormat.LAND:
        return FormatDetection(
            DocumentFormat.LAND, psl_detection.header_line_index
        )

    if (
        core.format is DocumentFormat.UNKNOWN
        and core.reason == REFUSAL_MISSING_ROLES
    ):
        from . import parsers_otherh as otherh

        otherh_detection = otherh.detect_otherh_layout(text)
        if otherh_detection.layout is otherh.OtherHLayout.KOBBESS:
            return FormatDetection(
                DocumentFormat.OTHERH, otherh_detection.header_line_index
            )

    return core


def detect_document_format_details(text: str | None) -> FormatDetection:
    """Classify a document from its content, fail-closed, with the reason.

    The registry's own core answer plus the M071 parser modules' signatures
    (:func:`_detect_with_satellite_parsers`).  A nested call made while a
    satellite detector is consulting the registry (PSL's SPOUSE / PROSE
    branch does) receives the core answer and never re-enters the consult.
    """
    if _SATELLITE_DETECTION_IN_PROGRESS.get():
        return _detect_registry_core_details(text)
    token = _SATELLITE_DETECTION_IN_PROGRESS.set(True)
    try:
        return _detect_with_satellite_parsers(text)
    finally:
        _SATELLITE_DETECTION_IN_PROGRESS.reset(token)


def detect_document_format(text: str | None) -> DocumentFormat:
    """The document's layout family from content alone (URL-independent).

    Returns :class:`DocumentFormat`; use
    :func:`detect_document_format_details` when the refusal reason and header
    position are needed (the parse path does).
    """
    return detect_document_format_details(text).format


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def parse_document(
    text: str | None,
    url: str = "",
    parser_version: str = PARSER_VERSION,
) -> ParsedDocument:
    """Detect and parse a document into format-neutral records.

    ``url`` is provenance only -- it never influences detection.  Every
    failure path returns an empty record set with a named refusal:

    * ``UNKNOWN`` carries the detection refusal (empty document, ambiguous or
      conflicting header, missing roles);
    * a recognised format with no registered parser is
      ``no-parser-registered``;
    * a parser that raises :class:`ParsingRefusal` refuses with that named,
      document-deterministic reason (``ewz-columns-unreliable``,
      ``gedlist-sigils-unreliable``, ``cem-columns-unreliable``,
      ``spouse-columns-unreliable``, ``renz-layout-unreliable``,
      ``renz-too-few-rows``, ``otherh-layout-unreadable``,
      ``glueckbm-columns-unreliable``, ``glueckbm-sections-unreliable``) and
      contributes no records;
    * a parser that raises anything else, or returns something other than
      :class:`ParsedRecord`, is ``parser-error`` and contributes no records.
      A half-emitted record set is never trusted.
    """
    detection = detect_document_format_details(text)
    fmt = detection.format
    if fmt is DocumentFormat.UNKNOWN:
        return ParsedDocument(
            format=fmt,
            parser_version=parser_version,
            records=(),
            refusal_reason=detection.reason,
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    parser = _PARSERS.get(fmt)
    if parser is None:
        return ParsedDocument(
            format=fmt,
            parser_version=parser_version,
            records=(),
            refusal_reason=REFUSAL_NO_PARSER,
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    try:
        produced = tuple(parser(text or ""))
    except ParsingRefusal as exc:
        # Document-deterministic: the same bytes always refuse the same way,
        # so this reason is cacheable (it is deliberately absent from
        # _UNCACHEABLE_REFUSALS).  Logged at DEBUG with the URL only -- the
        # per-document line already carries the refusal.
        logger.debug(
            "non-bessarabian parser refused: format=%s url=%s reason=%s",
            fmt.value,
            url,
            exc.reason,
        )
        return ParsedDocument(
            format=fmt,
            parser_version=parser_version,
            records=(),
            refusal_reason=exc.reason,
            header_line_index=detection.header_line_index,
            document_url=url,
        )
    except Exception as exc:  # fail closed: a broken parser is a refusal
        logger.warning(
            "non-bessarabian parser failed: format=%s url=%s error=%s",
            fmt.value,
            url,
            type(exc).__name__,
        )
        return ParsedDocument(
            format=fmt,
            parser_version=parser_version,
            records=(),
            refusal_reason=REFUSAL_PARSER_ERROR,
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    if not all(isinstance(record, ParsedRecord) for record in produced):
        logger.warning(
            "non-bessarabian parser contract violation: format=%s url=%s",
            fmt.value,
            url,
        )
        return ParsedDocument(
            format=fmt,
            parser_version=parser_version,
            records=(),
            refusal_reason=REFUSAL_PARSER_ERROR,
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    return ParsedDocument(
        format=fmt,
        parser_version=parser_version,
        records=produced,
        refusal_reason=None,
        header_line_index=detection.header_line_index,
        document_url=url,
    )


# ---------------------------------------------------------------------------
# M071 satellite parser modules: dispatch-table adapters
# ---------------------------------------------------------------------------
#
# The four M071 modules own their layouts' row models and subject-relative
# projections; this registry owns the detection order, the dispatch table and
# the parsed-document cache.  The adapters below translate a module's document
# into the registry's cache-safe ``ParsedRecord`` rows -- the cache stores
# records only, never the source text, so a warm-cache replay must be able to
# project without the module's row objects.
#
# Each module ships its own ``records_as_parsed``; the wrappers use it wherever
# it preserves everything the projection reads.  WAR is the one exception:
# the module adapter drops a parent-child row's own person data (the child's
# stated birth, which is that layout's headline fact) and a marriage row's
# event date, because both live on the record's persons/edges rather than on
# the flattened rows.  ``_war_records_as_parsed`` keeps them in the registry's
# existing fields so a cached replay cannot lose them.


def _raise_parsing_refusal(document_url: str, reason: str | None) -> None:
    """Translate a module refusal into the registry's own refusal.

    ``parser-error`` names a broken parser, not a property of the document, so
    it is raised as an ordinary exception and lands in the registry's
    fail-closed catch-all (which keeps it uncacheable); every other reason is
    document-deterministic and therefore a cacheable ``ParsingRefusal``.
    """
    if reason == REFUSAL_PARSER_ERROR:
        raise RuntimeError(f"satellite parser failed: url={document_url}")
    raise ParsingRefusal(reason or REFUSAL_PARSER_ERROR)


def _parse_otherh_records(text: str) -> Iterable[ParsedRecord]:
    """Dispatch an OTHERH document to the layout that owns its grammar.

    The glueckbm grammar keeps its one home in this module
    (:func:`_parse_glueckbm_records`, M055/S04); the kobbess two-line index is
    read by ``parsers_otherh``.  The old OTHERH bucket table (a columnar header
    no signature claims) still refuses ``otherh-layout-unreadable`` -- now from
    the module's detector rather than this parser's header check.
    """
    from .parsers_otherh import (
        OtherHLayout,
        detect_otherh_layout,
        parse_otherh_document,
        records_as_parsed,
    )

    if detect_otherh_layout(text).layout is not OtherHLayout.KOBBESS:
        return _parse_glueckbm_records(text)

    document = parse_otherh_document(text)
    if document.refusal_reason:
        _raise_parsing_refusal(document.document_url, document.refusal_reason)
    return records_as_parsed(document)


def _parse_psl_records(text: str) -> Iterable[ParsedRecord]:
    """Read a PROSE or LAND document through ``parsers_prose_spouse_land``.

    The SPOUSE branch of that module is not registered here: the M055/S02
    ``_parse_spouse_records`` parser already owns that format and its review
    projection, and the module's SPOUSE lift reuses the same column grammar.
    """
    from .parsers_prose_spouse_land import parse_psl_document, records_as_parsed

    document = parse_psl_document(text)
    if document.refusal_reason:
        _raise_parsing_refusal(document.document_url, document.refusal_reason)
    return records_as_parsed(document)


def _parse_gedlist_ship_records(text: str) -> Iterable[ParsedRecord]:
    """Read a GEDLIST sigil list or one of the ship/emigration tables."""
    from .parsers_gedlist_ship import (
        parse_gedlist_ship_document,
        records_as_parsed,
    )

    document = parse_gedlist_ship_document(text)
    if document.refusal_reason:
        _raise_parsing_refusal(document.document_url, document.refusal_reason)
    return records_as_parsed(document)


def _war_records_as_parsed(document) -> tuple[ParsedRecord, ...]:
    """Cache-safe records for a ``parsers_war.WarDocument``.

    Kept here (rather than using the module's ``records_as_parsed``) because
    the registry's cache holds records only and the projection must be able to
    replay a WAR-BIRTH row's own person data and a WAR-MARRIAGE row's stated
    date.  The module's adapter deliberately cannot express those, which is
    why its own docstring asks the wiring to dispatch to
    ``project_war_document``; the registry instead keeps the data in the flat
    row, the same seam every cached format uses.

    * MARRIAGE -> one ``kind="spouse"`` row per row that names both spouses
      (a row naming one person states no relationship and no birth -- an age at
      marriage is not a birth date, so nothing is emitted for it);
    * BIRTH -> one ``kind="birth"`` row carrying the child's own stated birth
      plus the fully-named parent cells as ``father``/``mother``;
    * EXECUTION -> one ``kind="death"`` row with the executed person's stated
      birth/death;
    * INDEX -> one ``kind="person"`` name-mention row.
    """
    from .parsers_war import WarLayout

    rows: list[ParsedRecord] = []
    for record in document.records:
        anchor = record.persons[0] if record.persons else None
        if document.layout is WarLayout.MARRIAGE:
            spouse = next(
                (person for person in record.persons if person.role == "spouse"),
                None,
            )
            if anchor is None or spouse is None:
                continue
            edge = record.edges[0] if record.edges else None
            rows.append(
                ParsedRecord(
                    row_index=record.row_index,
                    raw_line=record.raw_line,
                    role="spouse",
                    kind="spouse",
                    name=anchor.name,
                    spouse=spouse.name,
                    event_date=edge.event_date if edge else None,
                    event_place=edge.event_place if edge else None,
                )
            )
            continue

        if anchor is None:
            continue
        # ``parsers_war`` anchors every parent-child edge on the parent with a
        # direction-free ``role="parent"`` and records the parent's sex from
        # the column it came from; the registry's flat ``father``/``mother``
        # cells carry that distinction.
        father = next(
            (edge.anchor for edge in record.edges if edge.anchor_sex == "M"),
            None,
        )
        mother = next(
            (edge.anchor for edge in record.edges if edge.anchor_sex == "F"),
            None,
        )
        rows.append(
            ParsedRecord(
                row_index=record.row_index,
                raw_line=record.raw_line,
                role="person",
                kind=record.kind,
                name=anchor.name,
                sex=anchor.sex,
                birth_date=anchor.birth_date,
                birth_place=anchor.birth_place,
                death_date=anchor.death_date,
                death_place=anchor.death_place,
                father=father,
                mother=mother,
            )
        )
    return tuple(rows)


def _parse_war_records(text: str) -> Iterable[ParsedRecord]:
    """Read a War Records document through ``parsers_war``."""
    from .parsers_war import parse_war_document

    document = parse_war_document(text)
    if document.refusal_reason:
        _raise_parsing_refusal(document.document_url, document.refusal_reason)
    return _war_records_as_parsed(document)


def _parse_chronicle_records(text: str) -> Iterable[ParsedRecord]:
    """Read a CHRONICLE narrative index through ``parsers_chronicle``.

    The module's own ``parse_chronicle_document`` / ``records_as_parsed``
    already carry everything the projection reads (the anchor's own birth,
    each kept parent edge with the child's birth, the marriage year), so the
    adapter only translates a named refusal into the registry's own.  The
    projection is review-gated: ``_project_records`` dispatches CHRONICLE to
    :func:`_project_chronicle_records` before importing any fact type, so a
    registered parser cannot create a graph edge (D208).
    """
    from .parsers_chronicle import parse_chronicle_document, records_as_parsed

    document = parse_chronicle_document(text)
    if document.refusal_reason:
        _raise_parsing_refusal(document.document_url, document.refusal_reason)
    return records_as_parsed(document)



# --- EWZ: the resettlement film index --------------------------------
#
# One person per row: a verbatim "Surname, Given" name, an optional day+month,
# a year and birth place, film/frame provenance, and a free-text remarks cell
# that may add a maiden name (``geb.``) or a death (``gest. <date> [place]``).
# The document states no parents and no spouse, so this parser emits
# birth/death person facts only -- consecutive rows sharing a film+frame
# number are one household, but that is an inference the source never states.
#
# These are fixed-width tables whose columns a naive splitter misreads (see
# docs/vital_record_formats.md section 3a: "Neu Arcis Johann" is a place and a
# father fused, not a person), so the column geometry comes from the same
# hybrid splitter the survey validated on ewzms131.txt.

#: The EWZ header's day-month column, written "D/M".  Deliberately narrow: a
#: generic "date" match would let a "Death Date" column be read as a birth
#: day+month.
_EWZ_DAY_MONTH_LABEL_RE = re.compile(r"(?:\bd\s*/\s*m\b|\bday\b|\bmonth\b)")
_EWZ_PLACE_LABEL_RE = re.compile(r"\bplace\b")
_EWZ_REMARKS_LABEL_RE = re.compile(r"\bremarks?\b")
#: The year band is "Year Birth Place": the year leads, the place follows.
_EWZ_LEADING_YEAR_RE = re.compile(r"^(?P<year>1[5-9]\d\d|20\d\d)\b")
#: The frame is a right-aligned number ahead of the remarks in its band; the
#: real header writes them as one single-space token ("Frame Remarks"), so a
#: leading number is frame provenance, not part of the remark.
_EWZ_FRAME_PREFIX_RE = re.compile(r"^\d+\s+")
#: A death remark: ``gest. 1916 Josefstal``.  The tail stops at the next
#: comma/semicolon so a following remark cannot be read as the death place.
_EWZ_GEST_RE = re.compile(r"\bgest\.\s*(?P<tail>[^,;]+)", re.IGNORECASE)


def _ewz_band_roles(labels: Sequence[str]) -> dict[str, int] | None:
    """Map the EWZ header's bands onto the cells a row needs.

    Labels are matched rather than positions: the hybrid splitter snaps
    header offsets onto data gutters, and a label that straddles two real
    columns is split in two ("Year Birth" | "Place"), so the band list can be
    five or six long while naming the same roles.  The name and year bands are
    required -- without them there is no person and no birth data to read; the
    day-month and frame/remarks bands are optional, because their absence
    withholds precision instead of inventing it.
    """
    roles: dict[str, int] = {}
    for index, label in enumerate(labels):
        low = label.lower()
        if "name" not in roles and any(t in low for t in _NAME_LABEL_TOKENS):
            roles["name"] = index
        elif "day_month" not in roles and _EWZ_DAY_MONTH_LABEL_RE.search(low):
            roles["day_month"] = index
        elif "year" not in roles and "year" in low:
            roles["year"] = index
        elif "place" not in roles and _EWZ_PLACE_LABEL_RE.search(low):
            roles["place"] = index
        elif "remarks" not in roles and _EWZ_REMARKS_LABEL_RE.search(low):
            roles["remarks"] = index
    if "name" not in roles or "year" not in roles:
        return None
    return roles


def _ewz_band(fields: Sequence[str], roles: dict[str, int], role: str) -> str:
    """One row's cell for ``role``, or "" when the band is absent."""
    index = roles.get(role)
    if index is None or index >= len(fields):
        return ""
    return fields[index].strip()


def _ewz_death_from_remarks(remarks: str) -> tuple[str | None, str | None]:
    """The ``gest. <date> [place]`` reading of an EWZ remarks cell, if any.

    ``extraction._split_date_place`` supplies the split, so the reading cannot
    drift from the family-sheet parser's own date/place handling.  A
    ``gest.`` tail that does not start with a date (``gest. Schmidtheisler``)
    is not a death and is left unread: the maiden name is the existing
    ``de_geb`` self-alias pattern's business, and putting a name into the
    death_place field would be a wrong fact.
    """
    from .extraction import _split_date_place

    match = _EWZ_GEST_RE.search(remarks)
    if not match:
        return None, None
    date, place = _split_date_place(match.group("tail"))
    if not date:
        return None, None
    return date, place


def _parse_ewz_records(text: str) -> Iterable[ParsedRecord]:
    """Read one EWZ resettlement index into per-person records.

    Fail closed.  A document whose columns cannot be established, whose name
    or year band cannot be identified, or whose name cell comes back empty
    refuses with ``ewz-columns-unreliable`` rather than emitting misaligned
    people -- the failure mode the survey measured for every naive splitter
    (section 3a).  A truncated name is emitted verbatim: INV-02 makes it a
    distinct person for a human to merge, never a fuzzy match.
    """
    from .registers import _column_cuts, _cut, _data_rows

    detection = detect_document_format_details(text)
    if (
        detection.format is not DocumentFormat.EWZ
        or detection.header_line_index is None
    ):
        raise ParsingRefusal(REFUSAL_EWZ_COLUMNS)

    lines = text.splitlines()
    header = lines[detection.header_line_index]
    # Only the rows below the header: a title line can itself look like a
    # ``Surname, Given`` row ("Testdorf Birth Records, 1900-1910") and would
    # otherwise corrupt the data-derived gutter map.
    body = lines[detection.header_line_index + 1:]

    established = _column_cuts(header, body)
    if established is None:
        raise ParsingRefusal(REFUSAL_EWZ_COLUMNS)
    cuts, labels = established
    roles = _ewz_band_roles(labels)
    if roles is None:
        raise ParsingRefusal(REFUSAL_EWZ_COLUMNS)

    records: list[ParsedRecord] = []
    for row_index, raw in enumerate(_data_rows(body)):
        fields = _cut(raw, cuts)
        name = _ewz_band(fields, roles, "name")
        if not name:
            # The row has a name shape but the name band is empty: the cuts
            # do not line up with the data, so no cell of this row is trusted.
            raise ParsingRefusal(REFUSAL_EWZ_COLUMNS)

        day_month = _ewz_band(fields, roles, "day_month")
        year_cell = _ewz_band(fields, roles, "year")
        year_match = _EWZ_LEADING_YEAR_RE.match(year_cell)
        if year_match:
            year = year_match.group("year")
            birth_place = year_cell[year_match.end():].strip() or None
        else:
            year = None
            birth_place = year_cell or None
        place_index = roles.get("place")
        if (
            not birth_place
            and place_index is not None
            and place_index != roles.get("year")
        ):
            # A header whose "Year Birth Place" label was split over two real
            # columns keeps the place in its own band.
            birth_place = _ewz_band(fields, roles, "place") or None
        birth_date = " ".join(part for part in (day_month, year) if part) or None

        remarks = _EWZ_FRAME_PREFIX_RE.sub(
            "", _ewz_band(fields, roles, "remarks"), count=1
        )
        death_date, death_place = _ewz_death_from_remarks(remarks)

        records.append(
            ParsedRecord(
                row_index=row_index,
                raw_line=raw.rstrip(),
                role="person",
                kind="birth",
                name=name,
                birth_date=birth_date,
                birth_place=birth_place,
                death_date=death_date,
                death_place=death_place,
            )
        )
    return records


# --- GEDLIST: the sigil-delimited person list -----------------------
#
# Every document in this family carries the same legend line
# (``* = Born, + = Died, c = Christened, b = Buried``) and then one person per
# row with the sigils themselves as the delimiter -- the only family in the
# corpus that needs no column geometry at all (docs/vital_record_formats.md
# section 2).  A row reads ``Surname, Given * <birth date> * <birth place>
# + <death date> + <death place>``; the dates and places may be absent in any
# combination, down to a bare ``Surname, Given`` name-only row.
#
# The document states no parents and no spouse, so this family emits
# birth/death person facts only: no parent-cell and no marriage field is ever
# set, hence no parent-child or marriage edge can be inferred from GEDLIST.
#
# M071/S06 wired the *new* formats (SHIP, LAND, WAR, PROSE, kobbess) and left
# this family's row parser in place.  ``parsers_gedlist_ship`` (M071/S04) also
# ships a deeper GEDLIST grammar that reads the footnote-marker, blank-value
# and prose-preface shapes this parser refuses; registering it would change
# values on the operator's already-reviewed GEDLIST facts, so it is not
# enabled here -- that is a data-semantics change that needs a reviewed
# baseline (see docs/open_tasks.md section 80).  The record shape is identical
# (``role="person"``, no relationship fields), so either grammar projects
# through the generic person-fact path.


#: A standalone sigil: whitespace on both sides, so a ``+`` inside a name or a
#: place is not a delimiter.  The capturing group keeps the sigil in
#: ``re.split``'s output so the value that follows it keeps its meaning.
_GEDLIST_SIGIL_SPLIT_RE = re.compile(r"\s+([*+])\s+")


def _parse_gedlist_records(text: str) -> Iterable[ParsedRecord]:
    """Read one GEDLIST sigil list into per-person records.

    Fail closed.  A row whose sigils cannot be segmented into clean pairs -- an
    empty value, a sigil the splitter left embedded in a segment (trailing or
    adjacent sigils), or a third ``*``/``+`` -- makes the whole document refuse
    with ``gedlist-sigils-unreliable``: a half-read row is never trusted, and
    the family's contract is all-or-nothing (the same shape EWZ uses).

    A truncated name is emitted verbatim: INV-02 makes it a distinct person
    for a human to merge, never a fuzzy match.
    """
    from .registers import _data_rows

    detection = detect_document_format_details(text)
    if (
        detection.format is not DocumentFormat.GEDLIST
        or detection.header_line_index is None
    ):
        raise ParsingRefusal(REFUSAL_GEDLIST_SIGILS)

    lines = text.splitlines()
    # Only the rows below the legend: the legend line itself has the shape of
    # a ``Surname, Given`` row (``* = Born, + = Died ...``) and a title line
    # can too, so both would otherwise be read as people.
    body = lines[detection.header_line_index + 1:]

    records: list[ParsedRecord] = []
    for row_index, raw in enumerate(_data_rows(body)):
        line = raw.rstrip()
        segments = _GEDLIST_SIGIL_SPLIT_RE.split(line)
        # re.split with one capturing group always yields an odd-length list:
        # name, sigil, value, sigil, value, ...
        if len(segments) % 2 == 0:
            raise ParsingRefusal(REFUSAL_GEDLIST_SIGILS)

        name = segments[0].strip()
        if not name or "*" in name or "+" in name:
            raise ParsingRefusal(REFUSAL_GEDLIST_SIGILS)

        birth_values: list[str] = []
        death_values: list[str] = []
        for sigil, value in zip(segments[1::2], segments[2::2]):
            value = value.strip()
            # A stray sigil means the splitter could not segment the row (a
            # trailing sigil, or two sigils with no value between them).
            if not value or "*" in value or "+" in value:
                raise ParsingRefusal(REFUSAL_GEDLIST_SIGILS)
            (birth_values if sigil == "*" else death_values).append(value)

        # GEDCOM order: DATE precedes PLAC, so the first sigil value is the
        # date and the second the place.  More than two of either is a shape
        # this parser does not understand.
        if len(birth_values) > 2 or len(death_values) > 2:
            raise ParsingRefusal(REFUSAL_GEDLIST_SIGILS)

        records.append(
            ParsedRecord(
                row_index=row_index,
                raw_line=line,
                role="person",
                kind="birth",
                name=name,
                birth_date=birth_values[0] if birth_values else None,
                birth_place=birth_values[1] if len(birth_values) > 1 else None,
                death_date=death_values[0] if death_values else None,
                death_place=death_values[1] if len(death_values) > 1 else None,
            )
        )
    return records


# --- CEM: the cemetery listing --------------------------------------
#
# One person per row: a verbatim "Surname, Given" name, a death/burial date
# and the cemetery, followed by plot coordinates (Section/Lot/Row).  The
# date and cemetery cells are kept verbatim; the projection extracts the year
# with ``_year_of``.  The document states no parents and no spouse, so this
# parser emits burial/death person facts only -- no parent cell and no spouse
# field is ever set, hence no parent-child or marriage edge can be inferred.
#
# Section/Lot/Row are plot coordinates with no ``ParsedRecord`` field; they
# are deliberately not emitted, while ``raw_line`` preserves the full source
# row as evidence.
#
# CEM is a fixed-width table, so the column geometry comes from the same
# hybrid splitter the survey validated on the EWZ index and the Bessarabian
# registers (docs/vital_record_formats.md sections 3a and 3).

#: The cemetery listing's death/burial DATE band.
_CEM_DEATH_LABEL_RE = re.compile(
    r"\b(?:death|died|burial|buried|interred)\b", re.IGNORECASE
)
#: The cemetery listing's PLACE band (the cemetery or grave).
_CEM_PLACE_LABEL_RE = re.compile(r"\b(?:cemetery|grave|place)\b", re.IGNORECASE)


def _cem_band_roles(labels: Sequence[str]) -> dict[str, int] | None:
    """Map the CEM header's bands onto the cells a row needs.

    Labels are matched rather than positions, for the same reason EWZ does:
    the hybrid splitter snaps header offsets onto data gutters, so a label
    that straddles two real columns is split in two and the band list can be
    longer than the header's own tokens.  The name and death bands are
    required -- without them there is no person and no burial data to read;
    the cemetery band is optional, because its absence withholds a place
    instead of inventing one.
    """
    roles: dict[str, int] = {}
    for index, label in enumerate(labels):
        low = label.lower()
        if "name" not in roles and any(t in low for t in _NAME_LABEL_TOKENS):
            roles["name"] = index
        elif "death" not in roles and _CEM_DEATH_LABEL_RE.search(low):
            roles["death"] = index
        elif "place" not in roles and _CEM_PLACE_LABEL_RE.search(low):
            roles["place"] = index
    if "name" not in roles or "death" not in roles:
        return None
    return roles


def _cem_band(fields: Sequence[str], roles: dict[str, int], role: str) -> str:
    """One row's cell for ``role``, or "" when the band is absent."""
    index = roles.get(role)
    if index is None or index >= len(fields):
        return ""
    return fields[index].strip()


def _parse_cem_records(text: str) -> Iterable[ParsedRecord]:
    """Read one CEM cemetery listing into per-person burial records.

    Fail closed.  A document whose columns cannot be established, whose name
    or death band cannot be identified, or whose name cell comes back empty
    refuses with ``cem-columns-unreliable`` rather than emitting misaligned
    people -- a half-read row is never trusted, and the same all-or-nothing
    contract EWZ uses applies here.

    A truncated name is emitted verbatim: INV-02 makes it a distinct person
    for a human to merge, never a fuzzy match.
    """
    from .registers import _column_cuts, _cut, _data_rows

    detection = detect_document_format_details(text)
    if (
        detection.format is not DocumentFormat.CEM
        or detection.header_line_index is None
    ):
        raise ParsingRefusal(REFUSAL_CEM_COLUMNS)

    lines = text.splitlines()
    header = lines[detection.header_line_index]
    # Only the rows below the header: a title line can itself look like a
    # ``Surname, Given`` row ("Testdorf Cemetery Listings, 1950-1960") and
    # would otherwise corrupt the data-derived gutter map.
    body = lines[detection.header_line_index + 1:]

    established = _column_cuts(header, body)
    if established is None:
        raise ParsingRefusal(REFUSAL_CEM_COLUMNS)
    cuts, labels = established
    roles = _cem_band_roles(labels)
    if roles is None:
        raise ParsingRefusal(REFUSAL_CEM_COLUMNS)

    records: list[ParsedRecord] = []
    for row_index, raw in enumerate(_data_rows(body)):
        fields = _cut(raw, cuts)
        name = _cem_band(fields, roles, "name")
        if not name:
            # The row has a name shape but the name band is empty: the cuts
            # do not line up with the data, so no cell of this row is trusted.
            raise ParsingRefusal(REFUSAL_CEM_COLUMNS)

        death_cell = _cem_band(fields, roles, "death") or None
        place_cell = _cem_band(fields, roles, "place") or None

        records.append(
            ParsedRecord(
                row_index=row_index,
                raw_line=raw.rstrip(),
                role="person",
                kind="burial",
                name=name,
                death_date=death_cell,
                death_place=place_cell,
            )
        )
    return records


# --- SPOUSE: the name + spouse household index ----------------------
#
# One person per row: a verbatim "Surname, Given" name, the name of that
# person's spouse, and -- in the families that state them -- the person's own
# birth date/place.  ``docs/vital_record_formats.md`` section 1 measures the
# family as "one person + one named spouse" (9 docs, 76,257 rows); it does not
# record a per-row role column, so the subject's role label is the label the
# document itself gives the person column ("person" for a plain
# ``Last, First`` band, ``husband``/``wife``/... when the band says so) and an
# optional explicit ``Relation``/``Role`` column overrides it per row.
#
# The row is a *relationship statement*, not an event: ``kind`` is
# ``"spouse"`` even when the table also carries a marriage year.  A stated
# marriage year/place is deliberately left unread (the same choice CEM makes
# for its plot coordinates); ``raw_line`` preserves the whole source row as
# evidence, and a marriage event claim is not this format's to make.
#
# SPOUSE is a fixed-width table, so the column geometry comes from the same
# hybrid splitter the survey validated on the EWZ index and the Bessarabian
# registers (docs/vital_record_formats.md sections 3a and 3).  A spouse cell
# that is blank states no spouse for that person -- absence is honest and the
# record keeps the person.  A document whose *whole* spouse band is blank did
# not establish its columns, so it refuses rather than emitting rows with no
# relationship in them.

#: The SPOUSE family's spouse-name band.  Matched before the name band so a
#: ``Spouse`` label can never be read as the row's own person.
_SPOUSE_SPOUSE_LABEL_RE = re.compile(r"\bspouse\b", re.IGNORECASE)
#: The SPOUSE family's birth band(s).  "Birth Year" is the date, "Birth
#: Place" the place, and a combined "Year Birth Place" label is split per
#: row through ``extraction._split_date_place`` so the reading cannot drift
#: from the family-sheet parser's own date/place handling.
_SPOUSE_BIRTH_LABEL_RE = re.compile(r"\b(?:birth|born)\b", re.IGNORECASE)
_SPOUSE_DATE_LABEL_RE = re.compile(
    r"\b(?:date|year|day|month)\b", re.IGNORECASE
)
_SPOUSE_PLACE_LABEL_RE = re.compile(
    r"\b(?:place|town|village|parish)\b", re.IGNORECASE
)
#: An explicit per-row role column.  Deliberately narrow: "Status" can be a
#: marital status or a residence status, not the subject's relation.
_SPOUSE_ROLE_LABEL_RE = re.compile(
    r"\b(?:relation|relationship|role)\b", re.IGNORECASE
)
#: The role words a person-band label can carry ("Husband Last, First").
_SPOUSE_ROLE_WORD_RE = re.compile(
    r"\b(?:husband|wife|widow|widower)\b", re.IGNORECASE
)
#: The role label a document that names no role states.  The generic
#: ``ParsedRecord`` vocabulary's own default -- never a guessed husband/wife.
_SPOUSE_DEFAULT_ROLE = "person"


def _normalize_spouse_role_label(text: str | None) -> str | None:
    """One role label as a stable lower-case token (whitespace collapsed)."""
    if not text:
        return None
    normalized = " ".join(text.split()).casefold()
    return normalized or None


def _spouse_band_roles(labels: Sequence[str]) -> dict[str, int] | None:
    """Map the SPOUSE header's bands onto the cells a row needs.

    Labels are matched rather than positions, for the same reason EWZ and CEM
    do: the hybrid splitter snaps header offsets onto data gutters, so a label
    that straddles two real columns is split in two and the band list can be
    longer than the header's own tokens.

    Exactly one person-name band and exactly one spouse-name band are
    required -- two of either makes which endpoint is which ambiguous, so the
    document refuses instead of picking one.  A label naming *spouse birth*
    data (``Spouse Birth Year``) is not the spouse-name band and is left
    unread: the row model has one birth data set, and this format only states
    the subject's own.  Every other optional band (birth date/place, role)
    is at most one; a duplicate is the same ambiguity and refuses.
    """
    roles: dict[str, int] = {}
    name_bands: list[int] = []

    def claim(role: str, index: int) -> bool:
        if role in roles:
            return False
        roles[role] = index
        return True

    for index, label in enumerate(labels):
        low = label.lower()
        if _SPOUSE_SPOUSE_LABEL_RE.search(low):
            if _SPOUSE_BIRTH_LABEL_RE.search(low):
                # "Spouse Birth Year" / "Spouse Birth Place": this format
                # does not carry the relative's birth data, and the band must
                # not be mistaken for the spouse's name.
                continue
            if not claim("spouse", index):
                return None
            continue
        if _SPOUSE_ROLE_LABEL_RE.search(low):
            if not claim("role", index):
                return None
            continue
        if _SPOUSE_BIRTH_LABEL_RE.search(low):
            has_place = bool(_SPOUSE_PLACE_LABEL_RE.search(low))
            has_date = bool(_SPOUSE_DATE_LABEL_RE.search(low))
            if has_place and has_date:
                role = "birth_combined"
            elif has_place:
                role = "birth_place"
            elif has_date:
                role = "birth_date"
            else:
                # A bare "Birth" column may hold either half.
                role = "birth_combined"
            if not claim(role, index):
                return None
            continue
        if any(token in low for token in _NAME_LABEL_TOKENS):
            name_bands.append(index)
            continue
        # Anything else (marriage date/place, film/frame, notes) is not read
        # by this parser; ``raw_line`` still preserves it as evidence.

    if len(name_bands) != 1 or "spouse" not in roles:
        return None
    name_index = name_bands[0]
    if roles["spouse"] == name_index:
        return None
    roles["name"] = name_index
    return roles


def _spouse_band(fields: Sequence[str], roles: dict[str, int], role: str) -> str:
    """One row's cell for ``role``, or "" when the band is absent."""
    index = roles.get(role)
    if index is None or index >= len(fields):
        return ""
    return fields[index].strip()


def _spouse_default_role(labels: Sequence[str], roles: dict[str, int]) -> str | None:
    """The subject's role label for rows whose role column states none.

    Derived from the person-band label itself ("Husband Last, First" ->
    ``husband``); a plain name band yields ``person`` rather than guessing a
    sex from the name.  ``None`` means the header could not supply a label,
    which only happens when the band list drifted -- the caller refuses.
    """
    index = roles.get("name")
    if index is None or index >= len(labels):
        return None
    match = _SPOUSE_ROLE_WORD_RE.search(labels[index])
    return match.group(0).lower() if match else _SPOUSE_DEFAULT_ROLE


def _spouse_birth(
    fields: Sequence[str], roles: dict[str, int]
) -> tuple[str | None, str | None]:
    """The subject's stated (birth date, birth place), either or both None.

    A separate date and place band is read verbatim.  A combined band is
    split through ``extraction._split_date_place`` -- the family-sheet
    parser's own helper -- so a date is never passed off as a place.
    """
    date = _spouse_band(fields, roles, "birth_date") or None
    place = _spouse_band(fields, roles, "birth_place") or None
    combined = _spouse_band(fields, roles, "birth_combined")
    if combined:
        from .extraction import _split_date_place

        combined_date, combined_place = _split_date_place(combined)
        date = date or combined_date
        place = place or combined_place
    return date, place


def _parse_spouse_records(text: str) -> Iterable[ParsedRecord]:
    """Read one SPOUSE household index into per-person spouse records.

    Each record carries both endpoint names (``name`` and ``spouse``), the
    subject's role label, the row's zero-based index and its verbatim line.
    A blank spouse cell states no spouse for that person and is emitted as
    ``spouse=None`` -- never borrowed from a neighbour and never guessed.

    Fail closed.  A document whose columns cannot be established, whose
    person or spouse band cannot be identified unambiguously, whose name cell
    comes back empty, or whose spouse band is empty in every row refuses with
    ``spouse-columns-unreliable`` and contributes no records: a half-read row
    is never trusted, and the same all-or-nothing contract EWZ, GEDLIST and
    CEM use applies here.

    A truncated name is emitted verbatim: INV-02 makes it a distinct person
    for a human to merge, never a fuzzy match.
    """
    from .registers import _column_cuts, _cut, _data_rows

    detection = detect_document_format_details(text)
    if (
        detection.format is not DocumentFormat.SPOUSE
        or detection.header_line_index is None
    ):
        raise ParsingRefusal(REFUSAL_SPOUSE_COLUMNS)

    lines = text.splitlines()
    header = lines[detection.header_line_index]
    # Only the rows below the header: a title line can itself look like a
    # ``Surname, Given`` row ("Testdorf Household Index, 1900-1910") and would
    # otherwise corrupt the data-derived gutter map.
    body = lines[detection.header_line_index + 1:]

    established = _column_cuts(header, body)
    if established is None:
        raise ParsingRefusal(REFUSAL_SPOUSE_COLUMNS)
    cuts, labels = established
    roles = _spouse_band_roles(labels)
    if roles is None:
        raise ParsingRefusal(REFUSAL_SPOUSE_COLUMNS)
    default_role = _spouse_default_role(labels, roles)
    if default_role is None:
        raise ParsingRefusal(REFUSAL_SPOUSE_COLUMNS)

    records: list[ParsedRecord] = []
    rows_with_a_spouse = 0
    for row_index, raw in enumerate(_data_rows(body)):
        fields = _cut(raw, cuts)
        name = _spouse_band(fields, roles, "name")
        if not name:
            # The row has a name shape but the name band is empty: the cuts
            # do not line up with the data, so no cell of this row is trusted.
            raise ParsingRefusal(REFUSAL_SPOUSE_COLUMNS)

        spouse = _spouse_band(fields, roles, "spouse") or None
        if spouse:
            rows_with_a_spouse += 1

        role = _normalize_spouse_role_label(_spouse_band(fields, roles, "role"))
        birth_date, birth_place = _spouse_birth(fields, roles)

        records.append(
            ParsedRecord(
                row_index=row_index,
                raw_line=raw.rstrip(),
                role=role or default_role,
                kind="spouse",
                name=name,
                spouse=spouse,
                birth_date=birth_date,
                birth_place=birth_place,
            )
        )

    if not rows_with_a_spouse:
        # Every spouse cell was blank: the spouse band was not established,
        # so this is the geometry refusal, not a document of unmarried people.
        raise ParsingRefusal(REFUSAL_SPOUSE_COLUMNS)
    return records


# --- RENZ: the village family list ----------------------------------
#
# The Renz Compilations (the ``Village Compilations`` category) are a
# block-structured list, not a table: one family block per couple, separated
# by an ascii rule, grouped into surname sections.  The shape, measured on
# the public ``villages/link/danz-*.txt`` / ``gueld-*.txt`` / ``hoff-*.txt``
# files (docs/vital_record_formats.md section 1), is::
#
#     -AHLBERG-                     <- surname section marker
#
#     Anna Ahlberg                  <- subject, at column 0, "Given Surname"
#     1880                          <- the subject's own stated year (optional)
#             oo                    <- the couple sigil, indented; ``-1-oo`` /
#                                     ``-2-oo`` when a person married twice
#                     Johann Brenner   <- spouse, indented further
#                     1878             <- the spouse's own stated year (optional)
#     . . . . . . . . . . . . . . . . . . . . . . . . .   <- block rule
#
# A document whose rows are written inline (``Mustermann, Anna oo Mueller,
# Johann``) is the same statement on one line and is read as the same record.
#
# **The year beside each person is deliberately not read as birth, marriage or
# death data.**  The compilation states a year but never says which event it
# belongs to, and the rows disprove the obvious guess: one couple's stated
# years 1922 and 1879 cannot both be marriage years.  Reading it as a birth
# year would be a guess, so it stays where the reviewer can see it -- in
# ``raw_line``, verbatim.  What the parser *does* read as marriage data is a
# year/place stated *after the couple sigil* (``oo 1873 Testdorf``), which is
# the one position the document puts it in.
#
# The format states no parents and no children, so no parent-child edge can be
# inferred from a RENZ record.  Two names and a couple sigil are a
# *relationship statement*: the seam turns RENZ records into review-gate
# candidates only (M055/S03/T02), never a ``MarriageFact``.


def _renz_is_filler(raw: str) -> bool:
    """An ascii rule/filler line (``. . . .``, ``----``): never parsed."""
    return bool(_RENZ_FILLER_RE.match(raw))


def _renz_is_year_line(stripped: str) -> bool:
    """A line that is exactly one year -- a per-person stated year."""
    return bool(_RENZ_YEAR_LINE_RE.match(stripped))


def _renz_is_name_line(stripped: str, *, allow_comma: bool = False) -> bool:
    """Does this (stripped) line have the shape of a person-name line?

    A person line carries at least one letter and none of
    :data:`_RENZ_NAME_REJECT_CHARS` -- the digits and sentence punctuation the
    compilation's copyright/publisher front matter carries -- while the name
    punctuation the real files do use (hyphen, middle initial, ``?`` unknown
    given name, parentheses, brackets) stays allowed.  A line that fails this
    is never used as a subject or a spouse: the parser refuses rather than
    attributing a couple to a sentence (fail closed).

    ``allow_comma`` is set for an inline couple row, where the ``Surname,
    Given`` spelling puts the name's own comma inside the field.
    """
    if not stripped:
        return False
    reject = _RENZ_NAME_REJECT_CHARS - {","} if allow_comma else _RENZ_NAME_REJECT_CHARS
    if any(ch in reject for ch in stripped):
        return False
    # A name line carries at least one letter.  A single token is accepted
    # verbatim -- the real files state given-name-only entries (``Christina``)
    # and ``?`` for an unknown given name, and dropping the row or inventing a
    # surname split would be worse than passing the text to the reviewer.
    return any(ch.isalpha() for ch in stripped)


def _renz_marriage_data(tail: str) -> tuple[str | None, str | None]:
    """The (year, place) a statement after the couple sigil carries.

    ``oo 1873 Testdorf`` -> ``("1873", "Testdorf")``; ``oo Testdorf`` -> the
    place alone.  The values are kept verbatim -- the projection extracts the
    year with ``_year_of`` -- and a tail that states neither is ``(None,
    None)`` rather than an invented value.
    """
    tail = tail.strip()
    if not tail:
        return None, None
    match = _YEAR_RE.search(tail)
    if match:
        place = " ".join(
            (tail[: match.start()] + " " + tail[match.end():]).split()
        ).strip(" ,;")
        return match.group(1), (place or None)
    return None, tail


def _renz_block_spouse(
    lines: Sequence[str], marker_index: int
) -> tuple[str, int] | None:
    """The spouse line a couple marker introduces, and the block's end index.

    The spouse is the next non-blank line and must be indented: an unindented
    line belongs to the next family block, not to this couple.  An optional
    indented year line directly after it is consumed as part of the block but
    deliberately not read (see the section comment).  ``None`` means the
    marker states no spouse -- the block cannot be established.
    """
    j = marker_index + 1
    while j < len(lines) and not lines[j].strip():
        j += 1
    if j >= len(lines):
        return None
    raw = lines[j]
    if raw == raw.lstrip():
        return None
    if _RENZ_MARKER_RE.match(raw) or _renz_is_filler(raw):
        return None
    if not _renz_is_name_line(raw.strip()):
        return None
    end = j + 1
    k = end
    while k < len(lines) and not lines[k].strip():
        k += 1
    if (
        k < len(lines)
        and lines[k] != lines[k].lstrip()
        and _renz_is_year_line(lines[k].strip())
    ):
        end = k + 1
    return raw, end


def _renz_evidence(lines: Sequence[str], start: int, end: int) -> str:
    """The block's source lines, verbatim, blank edges trimmed.

    A couple is stated across several physical lines, so the reviewer's
    evidence is the contiguous block rather than one line -- the names, the
    stated years and the sigil exactly as the compilation printed them.
    """
    block = list(lines[start:end])
    while block and not block[0].strip():
        block.pop(0)
    while block and not block[-1].strip():
        block.pop()
    return "\n".join(block).rstrip()


def _parse_renz_records(text: str) -> Iterable[ParsedRecord]:
    """Read one RENZ village family list into per-couple records.

    Each record carries the two names verbatim (``name`` is the person the
    block is filed under, ``spouse`` the partner), ``kind="marriage"`` and a
    direction-free ``role="spouse"`` (a couple has no groom/bride side in
    this format), any marriage date/place stated after the couple sigil, the
    zero-based couple index and the verbatim block as evidence.

    Fail closed, all-or-nothing, like EWZ/GEDLIST/CEM/SPOUSE: a marker with no
    name line before it, a marker with no spouse line after it, or a couple row
    whose names cannot be read refuses by a named, document-deterministic
    reason and contributes no records.  A document that yields fewer than
    ``_RENZ_MIN_ROWS`` couples refuses as well.  A truncated or variant
    spelling is emitted verbatim -- INV-02 makes it a distinct person for a
    human to merge, never a fuzzy match.
    """
    detection = detect_document_format_details(text)
    if (
        detection.format is not DocumentFormat.RENZ
        or detection.header_line_index is None
    ):
        raise ParsingRefusal(REFUSAL_RENZ_LAYOUT)

    lines = text.splitlines()
    records: list[ParsedRecord] = []
    # The person a following couple marker is filed under, and where that
    # person's own statement starts (a first marriage's evidence starts at the
    # name line; a later marriage's starts at its own marker).
    subject: str | None = None
    subject_start: int | None = None

    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()

        if not stripped or _renz_is_filler(raw):
            i += 1
            continue

        if _RENZ_SECTION_RE.match(raw):
            # A new surname section: the previous section's subject must not
            # be carried into it.
            subject = None
            subject_start = None
            i += 1
            continue

        marker = _RENZ_MARKER_RE.match(raw)
        if marker:
            if subject is None:
                raise ParsingRefusal(REFUSAL_RENZ_LAYOUT)
            spouse_block = _renz_block_spouse(lines, i)
            if spouse_block is None:
                raise ParsingRefusal(REFUSAL_RENZ_LAYOUT)
            spouse_raw, end = spouse_block
            event_date, event_place = _renz_marriage_data(marker.group("tail"))
            records.append(
                ParsedRecord(
                    row_index=len(records),
                    raw_line=_renz_evidence(
                        lines,
                        subject_start if subject_start is not None else i,
                        end,
                    ),
                    role="spouse",
                    kind="marriage",
                    name=subject,
                    spouse=spouse_raw.strip(),
                    event_date=event_date,
                    event_place=event_place,
                )
            )
            # A later ``-2-oo`` belongs to the same person; its evidence
            # starts at its own marker rather than replaying the first block.
            subject_start = None
            i = end
            continue

        inline = _RENZ_INLINE_RE.match(raw)
        if inline:
            left = inline.group("left").strip()
            right = inline.group("right").strip()
            if not _renz_is_name_line(left, allow_comma=True) or not _renz_is_name_line(
                right, allow_comma=True
            ):
                raise ParsingRefusal(REFUSAL_RENZ_LAYOUT)
            records.append(
                ParsedRecord(
                    row_index=len(records),
                    raw_line=raw.rstrip(),
                    role="spouse",
                    kind="marriage",
                    name=left,
                    spouse=right,
                )
            )
            i += 1
            continue

        if _renz_is_year_line(stripped):
            # A per-person year line: deliberately unread (see section note).
            i += 1
            continue

        if raw == raw.lstrip() and _renz_is_name_line(stripped):
            subject = stripped
            subject_start = i
            i += 1
            continue

        # Any other line (the compilation's front matter, a stray note) is
        # not part of a couple block; the next name line replaces the subject.
        i += 1

    if len(records) < _RENZ_MIN_ROWS:
        # Detection agreed this is a village family list, yet the blocks do not
        # yield the minimum number of couples: the layout was not established.
        raise ParsingRefusal(REFUSAL_RENZ_TOO_FEW_ROWS)
    return records


# --- OTHERH / glueckbm: the dual-role parent-and-couple index ----------
#
# ``stpete/gluc/link/glueckbm.txt`` is the single richest unparsed document
# in the cache (docs/vital_record_formats.md section 1: 21,062 rows, 18,025
# naming a father, a mother and their child).  Its header states six
# fixed-width columns and, unusually, two role vocabularies per cell::
#
#     FATHER (GROOM)   MOTHER (BRIDE)   CHILD (MARRIAGE)   DATE   PLACE   SOURCE
#
# A **birth row** uses the first vocabulary: FATHER and MOTHER name the
# child's parents, CHILD names the child, and DATE/PLACE are the birth's.
# A **marriage row** uses the second: the first two cells name the GROOM and
# BRIDE (the header's own alternates), and the CHILD cell holds a literal
# ``--- marriage ---`` sentinel instead of a name, with DATE/PLACE the
# marriage's.  The row itself states which it is -- the sentinel is the
# document's own marker, not an inference from position or date -- so the
# parser reads both vocabularies without guessing.
#
# The format states no source outside the SOURCE cell (the film/item/page
# string), which stays in the verbatim row.  It is a *relationship* layout:
# birth rows state two parent-child relationships, marriage rows a couple.
# A record is therefore projected into review-gate candidates only (M055/S04
# T02), never into a fact or an edge from the parser path.
#
# Geometry comes from the same hybrid splitter EWZ/CEM/SPOUSE use, because
# this is a fixed-width table whose rows fill their columns (the survey's
# section 3a finding).  A row that states no readable child, or a parent cell
# that is not a ``surname, given`` name, is counted and skipped rather than
# refusing the whole document: the real file carries a handful of such rows
# out of 21,062, and discarding every other row over one defect is the RENZ
# over-strictness lesson.  The document-level failures -- no column bands, no
# usable rows, a section rule or a repeated header -- are the named refusals.


def _glueckbm_band_roles(labels: Sequence[str]) -> dict[str, int] | None:
    """Map the glueckbm header's bands onto the cells a row needs.

    Labels are matched rather than positions, for the same reason EWZ, CEM
    and SPOUSE do: the hybrid splitter snaps header offsets onto data
    gutters, so a label that straddles two real columns can arrive split in
    two.  Exactly one father/groom band, one mother/bride band, one
    child/marriage band and one date band are required; a duplicate band of
    any of them makes which cell is which ambiguous, so the document refuses
    rather than picking one.  Place and source are optional (a row may state
    neither); any other band is not read and stays in the verbatim row.
    """
    roles: dict[str, int] = {}

    def claim(role: str, index: int) -> bool:
        if role in roles:
            return False
        roles[role] = index
        return True

    for index, label in enumerate(labels):
        low = label.lower()
        if "father" in low or "groom" in low:
            if not claim("father", index):
                return None
        elif "mother" in low or "bride" in low:
            if not claim("mother", index):
                return None
        elif "child" in low or "marriage" in low:
            if not claim("child", index):
                return None
        elif "date" in low or "year" in low:
            if not claim("date", index):
                return None
        elif "place" in low:
            if not claim("place", index):
                return None
        elif "source" in low or "film" in low or "page" in low:
            if not claim("source", index):
                return None
    if not {"father", "mother", "child", "date"} <= roles.keys():
        return None
    return roles


def _glueckbm_band(
    fields: Sequence[str], roles: dict[str, int], role: str
) -> str:
    """One row's cell for ``role``, or "" when the band is absent."""
    index = roles.get(role)
    if index is None or index >= len(fields):
        return ""
    return fields[index].strip()


def _glueckbm_is_marker_like(cell: str) -> bool:
    """Does the child cell look like a marriage marker rather than a name?

    Only a cell that opens with a dash run or names ``marriage`` is
    marker-like; the sentinel itself is :func:`_glueckbm_is_marker`.
    """
    folded = cell.casefold()
    return folded.startswith("--") or "marriage" in folded


def _glueckbm_is_marker(cell: str) -> bool:
    """Is the child cell exactly the document's marriage sentinel?"""
    return bool(_GLUECKBM_MARRIAGE_SENTINEL_RE.match(cell.strip()))


def _glueckbm_is_section_rule(stripped: str) -> bool:
    """A standalone dashed line that names a section (``--- marriage ---``).

    A rule of dashes only is the table's drawing and is ignored; one carrying
    a word opens or ends a section, which switches the row semantics this
    format states per row.  That boundary is not established by this parser.
    """
    return bool(_GLUECKBM_SECTION_RULE_RE.match(stripped))


def _parse_glueckbm_records(text: str) -> Iterable[ParsedRecord]:
    """Read one glueckbm parent-and-couple index into records.

    A **birth row** yields ``role="child"``, ``kind="birth"``, ``name`` =
    the child, ``father``/``mother`` as stated, and ``birth_date``/
    ``birth_place`` from the date/place cells.  A **marriage row** yields
    ``role="spouse"`` (a couple has no privileged side, exactly as in RENZ),
    ``kind="marriage"``, ``name`` = the groom cell, ``spouse`` = the bride
    cell, and ``event_date``/``event_place``.  Every record keeps the row's
    zero-based data-row index and its verbatim line, so a reviewer sees the
    claim where the document printed it.

    Fail closed on the document, skip only the row.  A parser handed a
    document that is not OTHERH, or an OTHERH table of another layout,
    refuses as ``otherh-layout-unreadable``.  A glueckbm-shaped header whose
    six bands cannot be established (or which yields no readable row)
    refuses as ``glueckbm-columns-unreliable``.  A standalone section rule, a
    repeated section header, or a child cell that looks like the marriage
    marker but is not one refuses as ``glueckbm-sections-unreliable`` -- the
    row's event kind would otherwise be a guess.  A row the row grammar reads
    but whose cells are incomplete (no child, or a parent cell that is not a
    name) is skipped and counted, never repaired; a line the row grammar does
    not read at all is left in the source, uncounted.
    """
    from .registers import _column_cuts, _cut, _data_rows

    detection = detect_document_format_details(text)
    if (
        detection.format is not DocumentFormat.OTHERH
        or detection.header_line_index is None
    ):
        raise ParsingRefusal(REFUSAL_OTHERH_LAYOUT)

    lines = text.splitlines()
    header = lines[detection.header_line_index]
    if not _is_glueckbm_header(header.lower()):
        # An OTHERH table of one of the bucket's other ~25 layouts.
        raise ParsingRefusal(REFUSAL_OTHERH_LAYOUT)

    body = lines[detection.header_line_index + 1:]
    normalised_header = " ".join(header.split())
    for raw in body:
        stripped = raw.strip()
        if not stripped:
            continue
        if (
            _glueckbm_is_section_rule(stripped)
            or " ".join(stripped.split()) == normalised_header
        ):
            # A second section's header or a section rule: the document states
            # more than one row grammar under this geometry, and the boundary
            # between them is not something this parser can establish.
            raise ParsingRefusal(REFUSAL_GLUECKBM_SECTIONS)

    established = _column_cuts(header, body)
    if established is None:
        raise ParsingRefusal(REFUSAL_GLUECKBM_COLUMNS)
    cuts, labels = established
    roles = _glueckbm_band_roles(labels)
    if roles is None:
        raise ParsingRefusal(REFUSAL_GLUECKBM_COLUMNS)

    records: list[ParsedRecord] = []
    skipped = 0
    for row_index, raw in enumerate(_data_rows(body)):
        fields = _cut(raw, cuts)
        father = _glueckbm_band(fields, roles, "father")
        mother = _glueckbm_band(fields, roles, "mother")
        child = _glueckbm_band(fields, roles, "child")
        date = _glueckbm_band(fields, roles, "date") or None
        place = _glueckbm_band(fields, roles, "place") or None

        # This index states both parent cells in the same ``surname, given``
        # form every row of the real file uses.  A row that states no child,
        # or a parent cell that is not a name, states no relationship this
        # parser can read: count it and move on, never repair it.
        if (
            not father
            or "," not in father
            or not mother
            or "," not in mother
            or not child
        ):
            skipped += 1
            continue

        if _glueckbm_is_marker_like(child):
            if not _glueckbm_is_marker(child):
                # A mangled marker must never become a child named "marriage".
                raise ParsingRefusal(REFUSAL_GLUECKBM_SECTIONS)
            records.append(
                ParsedRecord(
                    row_index=row_index,
                    raw_line=raw.rstrip(),
                    role="spouse",
                    kind="marriage",
                    name=father,
                    spouse=mother,
                    event_date=date,
                    event_place=place,
                )
            )
            continue

        records.append(
            ParsedRecord(
                row_index=row_index,
                raw_line=raw.rstrip(),
                role="child",
                kind="birth",
                name=child,
                father=father,
                mother=mother,
                birth_date=date,
                birth_place=place,
            )
        )

    if not records:
        # Detection claimed the layout, yet no row states a readable
        # relationship: the columns were not established in practice (the same
        # all-or-nothing floor SPOUSE sets when every spouse cell is blank).
        raise ParsingRefusal(REFUSAL_GLUECKBM_COLUMNS)

    if skipped:
        # Row-level skips are observability, never a name: the count says how
        # much of the document was not readable, the verbatim rows stay in the
        # source for a human.
        logger.debug(
            "glueckbm: %d of %d data row(s) stated no readable child or "
            "parent cell and were skipped",
            skipped,
            skipped + len(records),
        )
    return records


# ---------------------------------------------------------------------------
# Parsed-document cache
# ---------------------------------------------------------------------------

#: Subdirectory of the response-cache root that holds parsed documents.  It is
#: a sibling of the response entries, never a replacement for them: this cache
#: only ever reads and writes ``<cache_dir>/parsed_documents/<key>.json``.
PARSED_CACHE_DIRNAME = "parsed_documents"

#: On-disk entry schema.  A different value is a corrupt/foreign entry, not a
#: migration: the cache is a pure optimisation and is rebuilt from source.
PARSED_CACHE_SCHEMA = 1

#: How many parsed documents the in-process LRU keeps.  A parsed entry is the
#: records only (not the source text), so this bounds memoised row data, and
#: the number of distinct documents an unbatched crawl can reach is already
#: bounded by the request budget (INV-04).
_MEMORY_CACHE_MAX_ENTRIES = 64

#: ``(document_url, parser_version, sha256(document_text))`` -> parsed result.
_MEMORY_CACHE: "OrderedDict[tuple[str, str, str], ParsedDocument]" = OrderedDict()

#: Process-lifetime counters.  Read them with :func:`parsed_cache_stats`.
_CACHE_STATS = {"hit": 0, "miss": 0, "corrupt": 0}


def document_content_hash(text: str | None) -> str:
    """The sha256 of the document bytes, as the cache identity sees them."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def _cache_identity_key(
    document_url: str, parser_version: str, source_sha256: str
) -> str:
    """The on-disk filename stem: sha256 of the canonical identity tuple."""
    payload = json.dumps(
        {
            "document_url": document_url or "",
            "parser_version": parser_version,
            "source_sha256": source_sha256,
        },
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def parsed_cache_key(
    document_url: str, parser_version: str, document_text: str | None
) -> str:
    """The deterministic cache key for one (url, parser version, content).

    Any of the three changing yields a different key, so the previous entry
    is simply not found -- invalidation needs no bookkeeping.
    """
    return _cache_identity_key(
        document_url, parser_version, document_content_hash(document_text)
    )


def _cache_dir_root(cache_dir: Path | str | None) -> Path | None:
    return None if cache_dir is None else Path(cache_dir)


def _cache_entry_path(base: Path, key: str) -> Path:
    return base / PARSED_CACHE_DIRNAME / f"{key}.json"


def _ensure_directory(path: Path) -> None:
    """Create ``path``, healing a broken symlink (mirrors ``cache_store``)."""
    try:
        path.mkdir(parents=True, exist_ok=True)
    except FileExistsError:
        if path.is_symlink():
            path.unlink()
            path.mkdir(parents=True, exist_ok=True)
        else:
            raise


_RECORD_FIELDS = {f.name for f in fields(ParsedRecord)}


def _record_to_dict(record: ParsedRecord) -> dict:
    return {f.name: getattr(record, f.name) for f in fields(ParsedRecord)}


def _record_from_dict(data: object) -> ParsedRecord:
    """Rebuild one record, rejecting any payload the writer did not produce.

    Unknown keys are rejected rather than ignored: a field the writer did not
    know (or a rename mid-flight) would otherwise be silently dropped and the
    fact it carried lost.
    """
    if not isinstance(data, dict):
        raise ValueError("record entry is not an object")
    unknown = set(data) - _RECORD_FIELDS
    if unknown:
        raise ValueError(f"record entry has unknown fields: {sorted(unknown)}")
    row_index = data.get("row_index")
    if not isinstance(row_index, int) or isinstance(row_index, bool):
        raise ValueError("record row_index is not an integer")
    raw_line = data.get("raw_line")
    if not isinstance(raw_line, str):
        raise ValueError("record raw_line is not a string")
    values = {}
    for name in _RECORD_FIELDS - {"row_index", "raw_line"}:
        value = data.get(name)
        if value is not None and not isinstance(value, str):
            raise ValueError(f"record field {name} is not a string")
        values[name] = value
    values.setdefault("role", None)
    if values["role"] is None:
        values["role"] = "person"
    return ParsedRecord(row_index=row_index, raw_line=raw_line, **values)


def _document_to_dict(parsed: ParsedDocument, source_sha256: str) -> dict:
    """The serialisable entry: provenance plus records, never the source."""
    return {
        "schema": PARSED_CACHE_SCHEMA,
        "format": parsed.format.value,
        "parser_version": parsed.parser_version,
        "source_sha256": source_sha256,
        "document_url": parsed.document_url,
        "refusal_reason": parsed.refusal_reason,
        "header_line_index": parsed.header_line_index,
        "records": [_record_to_dict(record) for record in parsed.records],
    }


def _document_from_dict(
    data: object,
    *,
    expected_url: str,
    expected_version: str,
    expected_sha256: str,
) -> ParsedDocument:
    """Rebuild a cached document, or raise ``ValueError`` if it is not ours.

    The identity checks are redundant with the filename's own hash (the key
    already includes all three), which is the point: a file copied, renamed or
    hand-edited into another key's slot must not be trusted.
    """
    if not isinstance(data, dict):
        raise ValueError("cache entry is not an object")
    if data.get("schema") != PARSED_CACHE_SCHEMA:
        raise ValueError("cache entry schema mismatch")
    if data.get("source_sha256") != expected_sha256:
        raise ValueError("cache entry content hash mismatch")
    if data.get("parser_version") != expected_version:
        raise ValueError("cache entry parser version mismatch")
    if (data.get("document_url") or "") != (expected_url or ""):
        raise ValueError("cache entry url mismatch")
    try:
        fmt = DocumentFormat(data.get("format"))
    except ValueError:
        raise ValueError("cache entry format is not a known DocumentFormat")
    refusal_reason = data.get("refusal_reason")
    if refusal_reason is not None and not isinstance(refusal_reason, str):
        raise ValueError("cache entry refusal reason is not a string")
    header_line_index = data.get("header_line_index")
    if header_line_index is not None and (
        not isinstance(header_line_index, int) or isinstance(header_line_index, bool)
    ):
        raise ValueError("cache entry header index is not an integer")
    records = data.get("records")
    if not isinstance(records, list):
        raise ValueError("cache entry records is not a list")
    return ParsedDocument(
        format=fmt,
        parser_version=expected_version,
        records=tuple(_record_from_dict(record) for record in records),
        refusal_reason=refusal_reason,
        header_line_index=header_line_index,
        document_url=expected_url,
    )


def _memory_get(
    key: tuple[str, str, str],
) -> ParsedDocument | None:
    entry = _MEMORY_CACHE.get(key)
    if entry is not None:
        _MEMORY_CACHE.move_to_end(key)
    return entry


def _memory_put(key: tuple[str, str, str], parsed: ParsedDocument) -> None:
    _MEMORY_CACHE[key] = parsed
    _MEMORY_CACHE.move_to_end(key)
    while len(_MEMORY_CACHE) > _MEMORY_CACHE_MAX_ENTRIES:
        _MEMORY_CACHE.popitem(last=False)


def _read_disk_entry(
    base: Path,
    key: str,
    *,
    expected_url: str,
    expected_version: str,
    expected_sha256: str,
) -> ParsedDocument | None:
    """One entry from disk, or ``None`` for a miss.

    A missing file is an ordinary miss.  Anything unreadable or unparseable is
    reported once (no names, path + reason only), counted under ``corrupt``
    and treated exactly like a miss -- a bad file can never crash a crawl or
    inject a half-record into the export.
    """
    path = _cache_entry_path(base, key)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as exc:
        _CACHE_STATS["corrupt"] += 1
        logger.warning(
            "parsed-document cache unreadable (ignored): path=%s error=%s",
            path,
            type(exc).__name__,
        )
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
        return _document_from_dict(
            data,
            expected_url=expected_url,
            expected_version=expected_version,
            expected_sha256=expected_sha256,
        )
    except ValueError as exc:
        _CACHE_STATS["corrupt"] += 1
        logger.warning(
            "parsed-document cache corrupt (ignored): path=%s reason=%s", path, exc
        )
        return None


def _write_disk_entry(
    base: Path, key: str, parsed: ParsedDocument, source_sha256: str
) -> None:
    """Atomically replace one entry; a failure is a warning, never an error."""
    path = _cache_entry_path(base, key)
    try:
        _ensure_directory(path.parent)
        payload = json.dumps(
            _document_to_dict(parsed, source_sha256),
            sort_keys=True,
            ensure_ascii=False,
        )
        tmp_path = path.with_name(path.name + ".tmp")
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, path)
    except OSError as exc:
        logger.warning(
            "parsed-document cache write failed (ignored): path=%s error=%s",
            path,
            type(exc).__name__,
        )


def parse_document_cached(
    text: str | None,
    url: str = "",
    *,
    parser_version: str = PARSER_VERSION,
    cache_dir: Path | str | None = None,
) -> tuple[ParsedDocument, bool]:
    """Parse a document, reusing a cached parse when the identity matches.

    Returns ``(parsed_document, cache_hit)``.  The identity is
    ``(document_url, parser_version, sha256(document_text))``; a parser-version
    bump, a changed document or a different URL is a different key and so a
    miss, with no invalidation pass needed.

    ``cache_dir`` is the response-cache root (the parsed entries live in its
    ``parsed_documents`` subdirectory).  ``None`` disables the cache entirely
    -- the ``--no-cache`` path -- so no memory entry is read or written and no
    file appears under a cache directory.

    Registry-dependent refusals (``no-parser-registered``, ``parser-error``)
    are never cached: they describe the process, not the document, so a parser
    registered or fixed later must take effect on the next call.
    """
    base = _cache_dir_root(cache_dir)
    source_sha256 = document_content_hash(text)
    key = (url or "", parser_version, source_sha256)

    if base is not None:
        cached = _memory_get(key)
        if cached is not None:
            _CACHE_STATS["hit"] += 1
            return cached, True

        cached = _read_disk_entry(
            base,
            _cache_identity_key(url, parser_version, source_sha256),
            expected_url=url,
            expected_version=parser_version,
            expected_sha256=source_sha256,
        )
        if cached is not None:
            _CACHE_STATS["hit"] += 1
            _memory_put(key, cached)
            return cached, True

    _CACHE_STATS["miss"] += 1
    parsed = parse_document(text, url, parser_version)

    if base is not None and parsed.refusal_reason not in _UNCACHEABLE_REFUSALS:
        _memory_put(key, parsed)
        _write_disk_entry(
            base,
            _cache_identity_key(url, parser_version, source_sha256),
            parsed,
            source_sha256,
        )

    return parsed, False


def clear_parsed_document_cache() -> None:
    """Drop every in-process entry (the on-disk entries are untouched)."""
    _MEMORY_CACHE.clear()


def reset_parsed_cache_stats() -> None:
    """Zero the hit/miss/corrupt counters (they are process-lifetime)."""
    for name in _CACHE_STATS:
        _CACHE_STATS[name] = 0


def parsed_cache_stats() -> dict[str, int]:
    """Cache counters plus the live LRU size, for tests and diagnostics."""
    return {
        **_CACHE_STATS,
        "memory_entries": len(_MEMORY_CACHE),
        "memory_max_entries": _MEMORY_CACHE_MAX_ENTRIES,
    }


# ---------------------------------------------------------------------------
# Candidate projection (the extraction seam)
# ---------------------------------------------------------------------------


@dataclass
class NonBessarabianResult:
    """Facts for the crawl subject from a non-Bessarabian document.

    The three fact lists hold the same fact types
    ``extraction.FamilySheetResult`` carries, in the same order the register
    path produces them, so the caller folds them with no type-specific
    handling.  ``candidates`` holds review-gate candidates instead: a
    relationship-bearing row the source states but no human has accepted yet
    (SPOUSE and RENZ today).  Candidates are never facts -- the caller that
    folds the three lists ignores them, which is what keeps a registered
    candidates-only parser from adding a graph edge.

    ``format``/``refusal_reason`` are the per-document observability record;
    ``cache_hit`` is set by the parsed-document cache when one is enabled.
    """

    person_facts: list = field(default_factory=list)
    parent_child_facts: list = field(default_factory=list)
    marriages: list = field(default_factory=list)
    candidates: list[CandidateFact] = field(default_factory=list)
    format: DocumentFormat = DocumentFormat.UNKNOWN
    refusal_reason: str | None = None
    cache_hit: bool = False


_variant_table_cache = None


def _variants():
    """The spelling-variant table, read once per process (mirrors
    ``registers._variants``; INV-02 matching never uses edit distance)."""
    global _variant_table_cache
    if _variant_table_cache is None:
        from .normalization import load_variant_table

        _variant_table_cache = load_variant_table()
    return _variant_table_cache


def _identity(given: str, surname: str):
    from .normalization import person_identity_key

    return person_identity_key(given, surname, _variants())


def _year_of(date: str | None) -> str | None:
    """The four-digit year a stated date carries, or None."""
    if not date:
        return None
    match = _YEAR_RE.search(date)
    return match.group(1) if match else None


def _split_full_name(raw: str | None) -> tuple[str, str]:
    """Split a record name into (given, surname) via extraction's helper.

    Imported lazily: ``extraction`` imports this module inside
    ``extract_relatives``, so a module-scope import would be circular.
    """
    if not raw:
        return "", ""
    from .extraction import split_full_name

    return split_full_name(raw)


def _candidate_year(date: str | None) -> int | None:
    """The four-digit year of a stated date as a candidate's ``int``.

    ``CandidateFact`` types its event years as ``int | None`` while the
    record model keeps the document's date verbatim; this is the one place
    the two vocabularies meet, and a date that states no year stays ``None``
    (absence is honest, never ``0``).
    """
    year = _year_of(date)
    return int(year) if year else None


def _project_spouse_candidates(
    parsed: ParsedDocument,
    subject_given: str,
    subject_surname: str,
    result: NonBessarabianResult,
) -> None:
    """Project SPOUSE records into review-gate spouse candidates.

    INV-01 applies exactly as it does to person facts: only a row that names
    the crawl subject emits anything.  A row naming somebody else is that
    person's statement about the subject, and its role label is the *other*
    person's role -- replaying it as the subject's would attribute a role the
    document never gave them.  A row whose subject cell names the subject but
    whose spouse cell is blank states no relationship and emits no candidate.

    One candidate per row (never one per couple): the row index and the
    verbatim line are the reviewer's provenance, and the stable id is
    content-derived, so a re-crawl that renumbers rows lands on the same id
    (D201).  Two rows with identical content collapse to one candidate --
    the store keys them on the same id, and a reviewer should not decide the
    same claim twice.

    Deliberately unread: the marriage year/place columns.  The row states a
    spouse relationship, so ``kind`` is ``"spouse"`` and the candidate's
    ``marriage_*`` fields stay ``None`` -- no marriage event claim is
    manufactured from a spouse index (the same choice the parser makes).
    """
    want = _identity(subject_given, subject_surname)
    seen: set[str] = set()

    for record in parsed.records:
        if not record.name or not record.spouse:
            continue
        given, surname = _split_full_name(record.name)
        if _identity(given, surname) != want:
            continue

        candidate = CandidateFact(
            format=DocumentFormat.SPOUSE.value,
            kind="spouse",
            role=record.role or _SPOUSE_DEFAULT_ROLE,
            subject_name=record.name,
            relative_name=record.spouse,
            document_url=parsed.document_url,
            row_index=record.row_index,
            evidence_snippet=record.raw_line,
            subject_birth_year=_candidate_year(record.birth_date),
            subject_birth_place=record.birth_place,
        )
        candidate_id = candidate_stable_id(candidate)
        if candidate_id in seen:
            continue
        seen.add(candidate_id)
        result.candidates.append(candidate)


def _project_renz_candidates(
    parsed: ParsedDocument,
    subject_given: str,
    subject_surname: str,
    result: NonBessarabianResult,
) -> None:
    """Project RENZ couple rows into review-gate marriage candidates.

    A RENZ record states a couple, not a subject-relative person claim, so
    either endpoint may be the crawl subject -- a graph person who appears
    only as the block's spouse still has a couple stated about them.  That is
    the one place this projection differs from the SPOUSE one (which can only
    anchor on the row's subject cell): a village family list is symmetric.

    The two names are stored sorted (case-insensitive, verbatim spellings) so
    the stored record is identical whichever endpoint the parser filed first,
    and ``role`` is the direction-free ``"spouse"`` the parser sets -- both
    are what make one couple yield one stable id regardless of row order
    (D201); :func:`candidate_stable_id` canonicalizes the two endpoints for
    ``kind == "marriage"``.

    A marriage year/place stated after the couple sigil is the one piece of
    event data the compilation carries, so it is read into ``marriage_*``.
    The per-person year lines stay unread (the document never says which
    event they belong to) and remain in the verbatim evidence.
    """
    want = _identity(subject_given, subject_surname)
    seen: set[str] = set()

    for record in parsed.records:
        if not record.name or not record.spouse:
            continue
        given, surname = _split_full_name(record.name)
        spouse_given, spouse_surname = _split_full_name(record.spouse)
        if want not in (
            _identity(given, surname),
            _identity(spouse_given, spouse_surname),
        ):
            continue

        subject_name, relative_name = sorted(
            (record.name, record.spouse),
            key=lambda name: (name.casefold(), name),
        )
        candidate = CandidateFact(
            format=DocumentFormat.RENZ.value,
            kind="marriage",
            role=record.role or "spouse",
            subject_name=subject_name,
            relative_name=relative_name,
            document_url=parsed.document_url,
            row_index=record.row_index,
            evidence_snippet=record.raw_line,
            marriage_year=_candidate_year(record.event_date),
            marriage_place=record.event_place,
        )
        candidate_id = candidate_stable_id(candidate)
        if candidate_id in seen:
            continue
        seen.add(candidate_id)
        result.candidates.append(candidate)


def _glueckbm_child_name(child: str, father: str) -> str | None:
    """The child cell as an identity-usable name, or ``None`` if it names
    nobody.

    The index prints the child's **given name(s) only** -- measured on the
    published document: 17,945 of 17,947 birth rows state no surname in the
    child band (15,584 one token, 2,301 two, 60 three, 2 four), while both
    parent cells always state ``surname, given``.  The surname is therefore
    implied by the row, exactly as a Bessarabian register's father cell
    implies it (``registers.py``), and it is the father's stated surname: a
    child of the couple takes the father's name.  This is a *document-stated*
    row convention read from the same line, not a similarity/matching guess --
    INV-02's ban is on fuzzy identity, and no name is compared or repaired
    here.

    A child cell that carries a comma states its own surname (the published
    document has two such cells) and is used verbatim.  A cell whose first
    token is not capitalised names nobody -- measured on the published file,
    550 cells are descriptors (``stillborn son``, ``not given``, ``(infant
    death, daughter``), a crossed-out ``+ <name>`` or a digit-leading date
    (one further lower-case cell carries a comma and is read verbatim) -- so
    it yields ``None`` and the row emits no parent-child candidate: an
    endpoint that cannot become a node is not a reviewable claim.
    """
    tokens = child.split()
    if not tokens:
        return None
    if "," in child:
        return child
    if not tokens[0][:1].isupper():
        return None
    _father_given, father_surname = _split_full_name(father)
    if not father_surname:
        return None
    return f"{father_surname}, {child}"


def record_name_cells(record: ParsedRecord) -> tuple[str, ...]:
    """Every name cell of *record* that can identify a person.

    The one home for "which names does this row state", used by the yield
    census's linearity filter (it groups a document's records under each
    person they name); the candidate projection applies the same resolution
    through :func:`_glueckbm_child_name`.  Cells are returned verbatim, with
    one resolution applied:

    a glueckbm birth row prints the child's given name only, with the surname
    implied by the row's father cell, so the *resolved* name replaces the raw
    cell -- that is the spelling a graph person can match, and the raw
    given-name-only cell names nobody on its own.  A cell that resolves to
    nobody (a stillbirth descriptor, a crossed-out name) is dropped.  The
    rule fires only on the shape that needs it -- a ``birth`` record whose
    name cell carries no comma and whose father cell carries a surname -- so
    every format whose records state full ``surname, given`` names is
    unaffected.
    """
    cells = [record.spouse, record.child, record.father, record.mother]
    name = record.name
    if name and record.kind == "birth" and record.father:
        name = _glueckbm_child_name(name, record.father)
    if name:
        cells.insert(0, name)
    return tuple(cell for cell in dict.fromkeys(cells) if cell)


def _project_glueckbm_candidates(
    parsed: ParsedDocument,
    subject_given: str,
    subject_surname: str,
    result: NonBessarabianResult,
) -> None:
    """Project glueckbm rows into review-gate parent-child and marriage
    candidates.

    A birth row states a child, a father and a mother, so it carries **two**
    parent-child claims; a marriage row states a couple, so it carries one
    marriage claim.  This is the one non-Bessarabian format whose rows state a
    parent-child relationship at all, and neither claim may become a graph
    edge before a human reviews it -- the same gate SPOUSE and RENZ sit
    behind.

    Parent-child candidates are anchored on the **parent**, never on the
    child: ``subject_name`` is the parent cell verbatim, ``role`` is that
    cell's own label (``"father"`` / ``"mother"``) and ``relative_name`` is
    the child.  Two reasons:

    * direction is then explicit.  ``CandidateFact`` stores one role for the
      candidate's subject, so anchoring on the child could only say
      ``role="child"`` twice and lose which of the two parents a claim is
      about -- the father/mother column labels are the document's own
      statement and must survive into the review queue;
    * one stated edge gets one identity.  Whichever endpoint the crawl was
      reading the document for -- the child climbing upward or the parent
      sweeping down -- the projection rebuilds the identical
      :class:`CandidateFact`, so D201's content-derived id collapses the two
      viewpoints to one claim a reviewer decides once.  (Had the candidate
      been anchored on the crawl subject instead, the same edge would have
      minted one id per viewpoint.)

    INV-01 is still exact: the row must name the crawl subject, and only the
    pair that *includes* the subject is emitted -- a row read for a father
    yields his father-child claim, not the mother's.  A row naming somebody
    else entirely emits nothing.

    The row's DATE/PLACE are the *child's* birth, so they are stored in
    ``relative_birth_year``/``relative_birth_place`` (the relative is the
    child), never as the parent's.  The child cell states a given name only,
    so its surname is resolved from the father cell by
    :func:`_glueckbm_child_name` before it becomes an endpoint; a cell that
    names nobody (a stillbirth descriptor, a crossed-out name, a date) emits
    no candidate, and a pair whose two endpoints resolve to one identity
    states no relationship (a person is not their own parent) and is skipped
    rather than queued for a review that could only reject it.

    A marriage row's two cells are the groom and the bride with no
    privileged side, so -- exactly as for RENZ -- the endpoints are stored
    sorted and ``role`` is the direction-free ``"spouse"``, and the stated
    marriage year/place come from the row's DATE/PLACE.  The parser reads
    both cells into ``name``/``spouse``; this projection reads both sides for
    the subject check and never re-derives the row's kind.

    No person fact, no ``ParentChildFact`` and no ``MarriageFact`` is built
    here.  The gate in :func:`_project_records` returns before any fact type
    is imported, so a glueckbm document cannot reach the graph from the
    parser path.
    """
    want = _identity(subject_given, subject_surname)
    seen: set[str] = set()

    def keep(candidate: CandidateFact) -> None:
        """Append *candidate* unless this document already stated it."""
        candidate_id = candidate_stable_id(candidate)
        if candidate_id in seen:
            return
        seen.add(candidate_id)
        result.candidates.append(candidate)

    for record in parsed.records:
        if record.kind == "marriage":
            if not record.name or not record.spouse:
                continue
            groom_given, groom_surname = _split_full_name(record.name)
            bride_given, bride_surname = _split_full_name(record.spouse)
            if want not in (
                _identity(groom_given, groom_surname),
                _identity(bride_given, bride_surname),
            ):
                continue
            subject_name, relative_name = sorted(
                (record.name, record.spouse),
                key=lambda name: (name.casefold(), name),
            )
            keep(
                CandidateFact(
                    format=DocumentFormat.OTHERH.value,
                    kind="marriage",
                    role="spouse",
                    subject_name=subject_name,
                    relative_name=relative_name,
                    document_url=parsed.document_url,
                    row_index=record.row_index,
                    evidence_snippet=record.raw_line,
                    marriage_year=_candidate_year(record.event_date),
                    marriage_place=record.event_place,
                )
            )
            continue

        child = record.name
        if not child:
            continue
        child_name = _glueckbm_child_name(child, record.father or "")
        if child_name is None:
            continue
        child_given, child_surname = _split_full_name(child_name)
        child_identity = _identity(child_given, child_surname)
        for parent_name, role in (
            (record.father, "father"),
            (record.mother, "mother"),
        ):
            if not parent_name:
                continue
            parent_given, parent_surname = _split_full_name(parent_name)
            parent_identity = _identity(parent_given, parent_surname)
            if want not in (child_identity, parent_identity):
                continue
            if parent_identity == child_identity:
                # The two cells name one identity, so the row states no
                # parent-child relationship a reviewer could accept.
                continue
            keep(
                CandidateFact(
                    format=DocumentFormat.OTHERH.value,
                    kind="parent-child",
                    role=role,
                    subject_name=parent_name,
                    relative_name=child_name,
                    document_url=parsed.document_url,
                    row_index=record.row_index,
                    evidence_snippet=record.raw_line,
                    relative_birth_year=_candidate_year(record.birth_date),
                    relative_birth_place=record.birth_place,
                )
            )


def _project_kobbess_person_facts(
    parsed: ParsedDocument,
    subject_given: str,
    subject_surname: str,
    result: NonBessarabianResult,
) -> None:
    """Emit the kobbess line's own person fact for the crawl subject.

    A kobbess row is *about* the person printed on its own line (unlike a
    glueckbm row, which is about a relationship), so that row's stated birth
    data is a person fact.  ``parsers_otherh.records_as_parsed`` files such a
    line with ``role="person"``; glueckbm rows never use that role, so the
    two layouts are distinguishable in the cached rows without a layout field.
    The marriage candidates those rows may also state are emitted by
    :func:`_project_glueckbm_candidates`, which reads their ``spouse`` cell.
    """
    from .extraction import PersonFact

    want = _identity(subject_given, subject_surname)
    seen: set[tuple] = set()
    for record in parsed.records:
        if record.role != "person" or not record.name:
            continue
        given, surname = _split_full_name(record.name)
        if _identity(given, surname) != want:
            continue
        birth_year = _year_of(record.birth_date)
        death_year = _year_of(record.death_date)
        fact_key = (
            record.name,
            birth_year,
            record.birth_place,
            death_year,
            record.death_place,
            record.sex,
        )
        if fact_key in seen:
            continue
        seen.add(fact_key)
        evidence = {
            name: record.raw_line
            for name, value in (
                ("birth_year", birth_year),
                ("birth_place", record.birth_place),
                ("death_year", death_year),
                ("death_place", record.death_place),
                ("sex", record.sex),
            )
            if value
        }
        result.person_facts.append(
            PersonFact(
                record.name,
                birth_year,
                record.birth_place,
                death_year,
                record.death_place,
                record.sex,
                None,
                True,
                document_url=parsed.document_url,
                evidence=evidence,
            )
        )


def _project_war_records(
    parsed: ParsedDocument,
    subject_given: str,
    subject_surname: str,
    result: NonBessarabianResult,
) -> None:
    """Project ``parsers_war`` rows: own-person facts, relationship candidates.

    The WAR layouts are review-gated exactly as the module's own projection
    defines them:

    * a ``kind="spouse"`` row (WAR-MARRIAGE) states a couple and yields one
      marriage candidate with sorted direction-free endpoints; a marriage row
      never yields a person fact (an age at marriage is not a birth date);
    * a ``kind="birth"``/``"death"``/``"person"`` row is about its own
      person, so a row naming the subject yields their stated person fact;
    * a ``father``/``mother`` cell on a row (WAR-BIRTH) states a parent-child
      claim anchored on the parent, emitted when either endpoint is the
      subject, and never a graph edge.

    Dedupe keys match the module projection: candidates on their content-\n    derived id, person facts on their own natural key.
    """
    from .extraction import PersonFact

    want = _identity(subject_given, subject_surname)
    seen_person: set[tuple] = set()
    seen_candidate: set[str] = set()

    def keep(candidate: CandidateFact) -> None:
        candidate_id = candidate_stable_id(candidate)
        if candidate_id in seen_candidate:
            return
        seen_candidate.add(candidate_id)
        result.candidates.append(candidate)

    for record in parsed.records:
        if record.kind == "spouse" and record.spouse:
            anchor_identity = _identity(*_split_full_name(record.name))
            relative_identity = _identity(*_split_full_name(record.spouse))
            if anchor_identity == relative_identity:
                continue
            if want not in (anchor_identity, relative_identity):
                continue
            first, second = sorted(
                (record.name, record.spouse),
                key=lambda name: (name.casefold(), name),
            )
            keep(
                CandidateFact(
                    format=DocumentFormat.WAR.value,
                    kind="marriage",
                    role="spouse",
                    subject_name=first,
                    relative_name=second,
                    document_url=parsed.document_url,
                    row_index=record.row_index,
                    evidence_snippet=record.raw_line,
                    marriage_year=_candidate_year(record.event_date),
                    marriage_place=record.event_place,
                )
            )
            continue

        given, surname = _split_full_name(record.name)
        own_identity = _identity(given, surname) if record.name else None
        if own_identity == want:
            # Every WAR layout except MARRIAGE has a row that is about its own
            # person (BIRTH, EXECUTION, INDEX), and a BIRTH row states that
            # birth even when it also proposes parent edges.  A marriage row
            # (``kind="spouse"``) never yields a person fact -- an age at
            # marriage is not a birth date -- and this branch is not reached
            # for it (the marriage branch above ``continue``s).
            birth_year = _year_of(record.birth_date)
            death_year = _year_of(record.death_date)
            fact_key = (
                record.name,
                birth_year,
                record.birth_place,
                death_year,
                record.death_place,
                record.sex,
            )
            if fact_key not in seen_person:
                seen_person.add(fact_key)
                evidence = {
                    name: record.raw_line
                    for name, value in (
                        ("birth_year", birth_year),
                        ("birth_place", record.birth_place),
                        ("death_year", death_year),
                        ("death_place", record.death_place),
                        ("sex", record.sex),
                    )
                    if value
                }
                result.person_facts.append(
                    PersonFact(
                        record.name,
                        birth_year,
                        record.birth_place,
                        death_year,
                        record.death_place,
                        record.sex,
                        None,
                        True,
                        document_url=parsed.document_url,
                        evidence=evidence,
                    )
                )

        for parent_name in (record.father, record.mother):
            if not parent_name or not record.name:
                continue
            parent_identity = _identity(*_split_full_name(parent_name))
            if want not in (own_identity, parent_identity):
                continue
            if parent_identity == own_identity:
                continue
            keep(
                CandidateFact(
                    format=DocumentFormat.WAR.value,
                    kind="parent-child",
                    role="parent",
                    subject_name=parent_name,
                    relative_name=record.name,
                    document_url=parsed.document_url,
                    row_index=record.row_index,
                    evidence_snippet=record.raw_line,
                    relative_birth_year=_candidate_year(record.birth_date),
                    relative_birth_place=record.birth_place,
                )
            )


def _project_prose_records(
    parsed: ParsedDocument,
    subject_given: str,
    subject_surname: str,
    result: NonBessarabianResult,
) -> None:
    """Project a PROSE narrative document as the M071 module defines it.

    A narrative row states relationships, so those become review candidates
    (anchored on the parent for a parent-child claim, sorted endpoints for a
    marriage); a row that states none is a name mention and contributes a
    person fact with no vitals.  No date is read by this grammar, so no fact or
    candidate invents one.  The SPOUSE and LAND branches are not here: SPOUSE
    keeps its own M055 parser and LAND's ``kind="person"`` rows fall through
    to the generic person-fact projection (they carry no vitals at all).
    """
    from .extraction import PersonFact

    want = _identity(subject_given, subject_surname)
    seen_person: set[str] = set()
    seen_candidate: set[str] = set()

    def keep(candidate: CandidateFact) -> None:
        candidate_id = candidate_stable_id(candidate)
        if candidate_id in seen_candidate:
            return
        seen_candidate.add(candidate_id)
        result.candidates.append(candidate)

    for record in parsed.records:
        if record.kind == "parent-child" and record.name and record.child:
            parent_identity = _identity(*_split_full_name(record.name))
            child_identity = _identity(*_split_full_name(record.child))
            if parent_identity == child_identity:
                continue
            if want not in (parent_identity, child_identity):
                continue
            keep(
                CandidateFact(
                    format=DocumentFormat.PROSE.value,
                    kind="parent-child",
                    role="parent",
                    subject_name=record.name,
                    relative_name=record.child,
                    document_url=parsed.document_url,
                    row_index=record.row_index,
                    evidence_snippet=record.raw_line,
                )
            )
            continue
        if record.kind == "marriage" and record.name and record.spouse:
            anchor_identity = _identity(*_split_full_name(record.name))
            relative_identity = _identity(*_split_full_name(record.spouse))
            if anchor_identity == relative_identity:
                continue
            if want not in (anchor_identity, relative_identity):
                continue
            first, second = sorted(
                (record.name, record.spouse),
                key=lambda name: (name.casefold(), name),
            )
            keep(
                CandidateFact(
                    format=DocumentFormat.PROSE.value,
                    kind="marriage",
                    role="spouse",
                    subject_name=first,
                    relative_name=second,
                    document_url=parsed.document_url,
                    row_index=record.row_index,
                    evidence_snippet=record.raw_line,
                )
            )
            continue
        if not record.name:
            continue
        given, surname = _split_full_name(record.name)
        if _identity(given, surname) != want:
            continue
        if record.name.casefold() in seen_person:
            continue
        seen_person.add(record.name.casefold())
        result.person_facts.append(
            PersonFact(
                record.name,
                None,
                None,
                None,
                None,
                None,
                None,
                True,
                document_url=parsed.document_url,
                evidence={"name": record.raw_line},
            )
        )


def _project_chronicle_records(
    parsed: ParsedDocument,
    subject_given: str,
    subject_surname: str,
    result: NonBessarabianResult,
) -> None:
    """Project CHRONICLE rows: a dated own-person fact, review candidates.

    A chronicle row states its anchor's birth and may propose a parent-child
    or a marriage edge.  The projection mirrors the WAR and PROSE gates
    (D208):

    * a ``kind="birth"``/``"person"`` row is about its own person, so a row
      naming the subject yields their stated birth fact (the date/place the
      row printed, plus the ``son``/``daughter`` word's sex);
    * a ``kind="parent-child"`` row is anchored on the parent with the child
      as the relative; it yields one parent-child candidate when either
      endpoint is the subject and the two endpoints are distinct identities;
    * a ``kind="marriage"`` row yields one direction-free marriage candidate
      (sorted endpoints, the stated marriage year) when either endpoint is
      the subject.

    A row that names neither endpoint as the subject emits nothing, and no
    branch builds a ``ParentChildFact`` or a ``MarriageFact`` -- a chronicle
    relationship is a review claim until an accepted decision is applied,
    never a pre-review graph edge.  Dedupe keys match the other review-gated
    projections: candidates on their content-derived id, person facts on
    their own natural key.
    """
    from .extraction import PersonFact

    want = _identity(subject_given, subject_surname)
    seen_person: set[tuple] = set()
    seen_candidate: set[str] = set()

    def keep(candidate: CandidateFact) -> None:
        candidate_id = candidate_stable_id(candidate)
        if candidate_id in seen_candidate:
            return
        seen_candidate.add(candidate_id)
        result.candidates.append(candidate)

    for record in parsed.records:
        if record.kind in ("birth", "person") and record.name:
            given, surname = _split_full_name(record.name)
            if _identity(given, surname) != want:
                continue
            birth_year = _year_of(record.birth_date)
            fact_key = (
                record.name,
                birth_year,
                record.birth_place,
                record.sex,
            )
            if fact_key in seen_person:
                continue
            seen_person.add(fact_key)
            evidence = {
                name: record.raw_line
                for name, value in (
                    ("birth_year", birth_year),
                    ("birth_place", record.birth_place),
                    ("sex", record.sex),
                )
                if value
            }
            result.person_facts.append(
                PersonFact(
                    record.name,
                    birth_year,
                    record.birth_place,
                    None,
                    None,
                    record.sex,
                    None,
                    True,
                    document_url=parsed.document_url,
                    evidence=evidence,
                )
            )
            continue

        if record.kind == "parent-child" and record.name and record.child:
            parent_identity = _identity(*_split_full_name(record.name))
            child_identity = _identity(*_split_full_name(record.child))
            if parent_identity == child_identity:
                continue
            if want not in (parent_identity, child_identity):
                continue
            keep(
                CandidateFact(
                    format=DocumentFormat.CHRONICLE.value,
                    kind="parent-child",
                    role="parent",
                    subject_name=record.name,
                    relative_name=record.child,
                    document_url=parsed.document_url,
                    row_index=record.row_index,
                    evidence_snippet=record.raw_line,
                    relative_birth_year=_candidate_year(record.birth_date),
                    relative_birth_place=record.birth_place,
                )
            )
            continue

        if record.kind == "marriage" and record.name and record.spouse:
            anchor_identity = _identity(*_split_full_name(record.name))
            relative_identity = _identity(*_split_full_name(record.spouse))
            if anchor_identity == relative_identity:
                continue
            if want not in (anchor_identity, relative_identity):
                continue
            first, second = sorted(
                (record.name, record.spouse),
                key=lambda name: (name.casefold(), name),
            )
            keep(
                CandidateFact(
                    format=DocumentFormat.CHRONICLE.value,
                    kind="marriage",
                    role="spouse",
                    subject_name=first,
                    relative_name=second,
                    document_url=parsed.document_url,
                    row_index=record.row_index,
                    evidence_snippet=record.raw_line,
                    marriage_year=_candidate_year(record.event_date),
                )
            )
            continue


def _project_records(
    parsed: ParsedDocument,
    subject_given: str,
    subject_surname: str,
    result: NonBessarabianResult,
) -> None:
    """Project a parsed document's records into subject-relative facts.

    INV-01: only records that name the crawl subject emit anything.  A
    register states one event per row and a list states one person per row,
    so the subject's own row is the only evidence this document has about
    them; replaying every other row as if it were the subject would attribute
    strangers' dates to the subject.

    SPOUSE, RENZ, OTHERH, WAR, PROSE and CHRONICLE are gated out before any
    fact is built.  Their records carry a ``spouse`` cell and (for glueckbm,
    the War birth index and a chronicle row) parent cells, so the generic
    branches below would emit a ``MarriageFact`` and ``ParentChildFact`` rows
    -- relationship edges the crawl would store before any human reviewed
    them.  Those formats are therefore projected into review candidates only
    (see :func:`_project_spouse_candidates`, :func:`_project_renz_candidates`,
    :func:`_project_glueckbm_candidates` plus
    :func:`_project_kobbess_person_facts`, :func:`_project_war_records`,
    :func:`_project_prose_records` and :func:`_project_chronicle_records`);
    the format's contract is that nothing reaches the graph until an accepted
    decision is applied.  EWZ, GEDLIST, CEM, SHIP and LAND fall through to the
    fact projection unchanged -- none of them states a relationship the parser
    reads.

    Dedup keys are the fact's own natural key, so a parser that repeats a row
    (or a cache replay) cannot double-emit.  No surname is inferred on this
    generic path: a parent cell is passed through exactly as the parser read
    it, and a format that needs an implied surname resolves it in its own
    code (the glueckbm child band does, in
    :func:`_glueckbm_child_name`).
    """
    if parsed.format is DocumentFormat.CHRONICLE:
        # The chronicle grammar states an own-person birth plus parent-child
        # and marriage claims.  It is behind the review gate exactly like WAR
        # and PROSE: a dated person fact for the subject's own row, candidates
        # for the relationships, never a graph edge (D208).
        _project_chronicle_records(
            parsed, subject_given, subject_surname, result
        )
        return

    if parsed.format is DocumentFormat.SPOUSE:
        _project_spouse_candidates(
            parsed, subject_given, subject_surname, result
        )
        return

    if parsed.format is DocumentFormat.RENZ:
        _project_renz_candidates(
            parsed, subject_given, subject_surname, result
        )
        return

    if parsed.format is DocumentFormat.OTHERH:
        _project_glueckbm_candidates(
            parsed, subject_given, subject_surname, result
        )
        # The kobbess half of the OTHERH bucket states its own person's birth
        # data on the row's own line; glueckbm rows never carry role="person".
        _project_kobbess_person_facts(
            parsed, subject_given, subject_surname, result
        )
        return

    if parsed.format is DocumentFormat.WAR:
        _project_war_records(parsed, subject_given, subject_surname, result)
        return

    if parsed.format is DocumentFormat.PROSE:
        _project_prose_records(parsed, subject_given, subject_surname, result)
        return

    from .extraction import MarriageFact, ParentChildFact, PersonFact

    url = parsed.document_url
    want = _identity(subject_given, subject_surname)

    seen_person: set[tuple] = set()
    seen_parent_child: set[tuple] = set()
    seen_marriage: set[tuple] = set()

    for record in parsed.records:
        given, surname = _split_full_name(record.name)
        subject_is_subject = bool(record.name) and _identity(given, surname) == want

        if subject_is_subject:
            birth_year = _year_of(record.birth_date)
            death_year = _year_of(record.death_date)
            fact_key = (
                record.name,
                birth_year,
                record.birth_place,
                death_year,
                record.death_place,
            )
            if fact_key not in seen_person:
                seen_person.add(fact_key)
                evidence = {
                    name: record.raw_line
                    for name, value in (
                        ("birth_year", birth_year),
                        ("birth_place", record.birth_place),
                        ("death_year", death_year),
                        ("death_place", record.death_place),
                        ("sex", record.sex),
                    )
                    if value
                }
                result.person_facts.append(
                    PersonFact(
                        record.name,
                        birth_year,
                        record.birth_place,
                        death_year,
                        record.death_place,
                        record.sex,
                        None,
                        True,
                        document_url=url,
                        evidence=evidence,
                    )
                )

            child_birth_year = _year_of(record.birth_date)
            for parent_name, parent_sex, other_parent in (
                (record.father, "M", record.mother),
                (record.mother, "F", record.father),
            ):
                if not parent_name:
                    continue
                pc_key = (parent_name, record.name, child_birth_year)
                if pc_key in seen_parent_child:
                    continue
                seen_parent_child.add(pc_key)
                result.parent_child_facts.append(
                    ParentChildFact(
                        parent_name,
                        record.name,
                        url,
                        record.raw_line,
                        child_birth_year=child_birth_year,
                        child_birth_place=record.birth_place,
                        co_parent_name=other_parent or None,
                        # The parent side is named by a parent cell, so it
                        # earns the crawl's bounded parent-cell hop.  The
                        # origin stays None: whether this family's cells
                        # behave like a Bessarabian register's independent
                        # father/mother columns is a per-parser question, not
                        # this generic projection's to assume.
                        parent_cell_only=True,
                        parent_sex=parent_sex,
                    )
                )

        # A parent-child record whose child column is the subject (the parent
        # row is this document's record about the subject's parent).
        if record.child:
            child_given, child_surname = _split_full_name(record.child)
            if record.name and _identity(child_given, child_surname) == want:
                pc_key = (record.name, record.child, _year_of(record.birth_date))
                if pc_key not in seen_parent_child:
                    seen_parent_child.add(pc_key)
                    result.parent_child_facts.append(
                        ParentChildFact(
                            record.name,
                            record.child,
                            url,
                            record.raw_line,
                            child_birth_year=_year_of(record.birth_date),
                            child_birth_place=record.birth_place,
                            parent_cell_only=True,
                        )
                    )

        # A marriage record states two full names.  The subject may be either
        # side; the pair is emitted subject-first so the two orderings of the
        # same row cannot produce two facts.
        if record.spouse:
            spouse_given, spouse_surname = _split_full_name(record.spouse)
            if subject_is_subject:
                spouse_a, spouse_b = record.name, record.spouse
            elif _identity(spouse_given, spouse_surname) == want:
                spouse_a, spouse_b = record.spouse, record.name
            else:
                spouse_a = spouse_b = None
            if spouse_a and spouse_b:
                couple = tuple(sorted((spouse_a, spouse_b)))
                year = _year_of(record.event_date)
                marriage_key = (*couple, year, record.event_place)
                if marriage_key not in seen_marriage:
                    seen_marriage.add(marriage_key)
                    result.marriages.append(
                        MarriageFact(
                            spouse_a=spouse_a,
                            spouse_b=spouse_b,
                            marriage_year=year,
                            marriage_place=record.event_place,
                            document_url=url,
                            evidence_snippet=record.raw_line,
                        )
                    )


def project_parsed_document(
    parsed: ParsedDocument,
    subject_given: str,
    subject_surname: str,
    *,
    cache_hit: bool = False,
) -> NonBessarabianResult:
    """Project an already-parsed document into subject-relative facts.

    The projection half of :func:`non_bessarabian_candidates`, split out for a
    caller that already holds a parsed document and must not re-parse it (the
    yield census projects one identity group at a time, several persons per
    document).  The rule is unchanged: only a record that names the subject
    emits anything (INV-01), so passing a subset of a document's records is
    equivalent to passing all of them for a subject whose identity those
    records carry.

    A SPOUSE, RENZ, OTHERH, WAR, PROSE or CHRONICLE document yields
    ``result.candidates`` and no fact lists: those formats are behind the
    review gate, and the projection never turns them into an edge.  A
    CHRONICLE row is the one exception that also yields a person fact -- the
    subject's own dated birth, which is not a relationship.
    """
    result = NonBessarabianResult(
        format=parsed.format,
        refusal_reason=parsed.refusal_reason,
        cache_hit=cache_hit,
    )
    if parsed.records:
        _project_records(parsed, subject_given, subject_surname, result)
    return result


def non_bessarabian_candidates(
    document_text: str,
    subject_given: str,
    subject_surname: str,
    document_url: str,
    *,
    subject_birth_year: str | None = None,
    subject_birth_place: str | None = None,
    cache_dir: Path | str | None = None,
    parser_version: str = PARSER_VERSION,
    candidate_store=None,
) -> NonBessarabianResult:
    """Facts (and review candidates) about the subject from a document.

    The EWZ resettlement index, the GEDLIST sigil list, the CEM cemetery
    listing, the SPOUSE household index, the RENZ village family list, the
    glueckbm parent-and-couple index, the WAR records family, the PROSE
    narrative rows and the CHRONICLE village-chronicle index are the formats
    with a registered parser; every other recognised format refuses with
    ``no-parser-registered`` and contributes nothing.  EWZ, GEDLIST and CEM
    emit subject-relative person facts; SPOUSE, RENZ and OTHERH emit **review
    candidates only** -- no person fact and no relationship edge; WAR and
    PROSE emit a subject's own person fact plus review candidates for the
    relationships; CHRONICLE emits the subject's dated birth fact plus review
    candidates for the stated relationships.  None of them emits a graph
    relationship edge, so registering them changes the parsed-document cache
    and the per-document DEBUG line but not the graph.

    ``candidate_store`` is the S01
    :class:`~odessa_tool.candidate_facts.CandidateStore` that persists review
    candidates.  ``None`` (every production caller in this slice) computes
    the candidates, reports their count and writes nothing; a caller that
    owns a store gets every candidate recorded in the store's append-only,
    status-carrying form.  Recording is the last step so the per-document
    line is emitted even if the store's write fails, and a write failure
    propagates: the review gate must not silently drop a candidate it was
    asked to keep.

    ``subject_birth_year``/``subject_birth_place`` are accepted for parity
    with ``registers.register_candidates``; a format whose rows can resolve a
    same-named subject by birth data will read them, and no format in this
    slice does.  ``cache_dir`` is the response-cache root: parsed documents are
    memoised in-process and, when it is not ``None``, persisted under
    ``<cache_dir>/parsed_documents/``; ``None`` disables the cache entirely.
    """
    parsed, cache_hit = parse_document_cached(
        document_text,
        document_url,
        parser_version=parser_version,
        cache_dir=cache_dir,
    )

    result = project_parsed_document(
        parsed, subject_given, subject_surname, cache_hit=cache_hit
    )

    if parsed.format is not DocumentFormat.UNKNOWN:
        # One line per recognised document: format, row count, candidate
        # count (total and per kind), cache outcome, parser version and
        # refusal reason.  The per-kind numbers are what tells a reviewer
        # whether a relationship format yielded parent-child claims, couple
        # claims or both without re-reading the document.  The URL is
        # provenance (the survey's rule); names are never logged.
        kind_counts: dict[str, int] = {}
        for candidate in result.candidates:
            kind_counts[candidate.kind] = kind_counts.get(candidate.kind, 0) + 1
        logged_kinds = (
            ",".join(
                f"{kind}={count}" for kind, count in sorted(kind_counts.items())
            )
            or "none"
        )
        logger.debug(
            "non-bessarabian document: format=%s rows=%d candidates=%d "
            "candidate_kinds=%s cache=%s parser_version=%s refusal=%s url=%s",
            parsed.format.value,
            len(parsed.records),
            len(result.candidates),
            logged_kinds,
            "hit" if cache_hit else "miss",
            parsed.parser_version,
            parsed.refusal_reason or "none",
            document_url,
        )

    if candidate_store is not None:
        for candidate in result.candidates:
            candidate_store.record_candidate(candidate)

    return result


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

#: EWZ is the first family whose columns the survey's hybrid splitter was
#: validated against (docs/vital_record_formats.md section 3a).  Registering it
#: is the whole dispatch-table change: the seam, the projection, the cache and
#: the per-document log line are format-neutral and need no per-format branch.
register_parser(DocumentFormat.EWZ, _parse_ewz_records)

#: GEDLIST keeps its M054 parser: M071/S06 wires the four modules' *new*
#: formats (SHIP, LAND, WAR, PROSE, OTHERH/kobbess) and leaves this family's
#: already-reviewed row semantics untouched.  The deeper
#: ``parsers_gedlist_ship`` grammar is available and is what SHIP uses; enabling
#: it for GEDLIST changes values in the operator's reviewed facts, so it is
#: deliberately not registered here (docs/open_tasks.md section 80).
register_parser(DocumentFormat.GEDLIST, _parse_gedlist_records)

#: CEM is another fixed-width table: the same hybrid splitter establishes its
#: name/death/cemetery bands, and the format-neutral projection turns each
#: subject row into burial/death person facts.  Registration is the whole
#: dispatch-table change (M054/S03).
register_parser(DocumentFormat.CEM, _parse_cem_records)

#: SPOUSE is registered behind the review gate (M055/S02): its records are
#: projected into ``CandidateFact(kind="spouse")`` rows and never into facts.
#: The projection gates on the format itself (see ``_project_records``), so
#: registration alone cannot create a relationship edge -- the slice's
#: load-bearing invariant.  Candidates are only persisted when the seam is
#: handed a ``CandidateStore``; the graph is untouched either way.
register_parser(DocumentFormat.SPOUSE, _parse_spouse_records)

#: RENZ is the second format behind the review gate (M055/S03): a village
#: family list states a *couple*, so its records are projected into
#: ``CandidateFact(kind="marriage")`` rows -- both endpoints, the stated
#: marriage data and the verbatim block -- and never into a ``MarriageFact``.
#: The projection gates on the format itself (see ``_project_records``), so
#: registration alone cannot create a marriage edge.  A RENZ record also
#: states no parent or child cell, so no parent-child edge is derivable.
register_parser(DocumentFormat.RENZ, _parse_renz_records)

#: OTHERH/glueckbm is the third format behind the review gate (M055/S04): its
#: rows state parent-child pairs (a child with a father and a mother) and,
#: where the child band holds the document's own ``--- marriage ---``
#: sentinel, a couple.  Records are projected into
#: ``CandidateFact(kind="parent-child")`` rows (parent-anchored, role
#: ``father``/``mother``, the child and its stated birth data as the relative)
#: and ``CandidateFact(kind="marriage")`` rows (sorted endpoints, the stated
#: marriage data), never into a ``ParentChildFact`` or ``MarriageFact``.
#: ``_project_records`` gates on the format before importing any fact type,
#: so registration cannot create an edge.  ``OTHERH`` is also the bucket for
#: every other table whose header no signature claims; those documents refuse
#: by name (``otherh-layout-unreadable``) inside the parser, so registering it
#: changes their refusal code from ``no-parser-registered`` to that named,
#: document-deterministic one and nothing else.  M071/S06 dispatches the bucket
#: between the glueckbm grammar above (still its one home) and the kobbess
#: two-line index in ``parsers_otherh``; a kobbess line yields its own person
#: fact, a kobbess couple yields a marriage candidate.
register_parser(DocumentFormat.OTHERH, _parse_otherh_records)

#: PROSE is the M071/S02 narrative-row grammar (``parsers_prose_spouse_land``).
#: It contributes review candidates for the relationships a narrative row
#: states and a name-mention person fact for the rest; no date is read, so no
#: vital is invented.  Before M071 the format had no parser and every prose
#: document refused ``no-parser-registered``.
register_parser(DocumentFormat.PROSE, _parse_psl_records)

#: LAND is the M071/S02 land/plat parcel index, a new format: its Twp + Rge +
#: Section + name header is what the registry refused as ``conflicting-headers``
#: before.  A parcel row states a person and their parcel, no relationship and
#: no vital event, so the generic projection emits one name-mention fact.
register_parser(DocumentFormat.LAND, _parse_psl_records)

#: WAR is the M071/S03 War Records family, a new format: four content-detected
#: layouts (marriage, birth-with-parents, execution, person index), all
#: marker-gated on the document's own collection words.  Marriage and
#: parent-child claims are review candidates -- never graph edges -- while the
#: row's own stated birth/death is a subject-relative person fact.
register_parser(DocumentFormat.WAR, _parse_war_records)

#: SHIP is the M071/S04 Ship & Immigration family, a new format: a flat index,
#: a sectioned arrival list or a frame-grouped name list.  None states a
#: relationship, so the generic person-fact projection is safe.
register_parser(DocumentFormat.SHIP, _parse_gedlist_ship_records)

#: CHRONICLE is the M082 village-chronicle narrative index (S01 detection, S03
#: parser).  A row states its anchor's own birth and may propose a
#: parent-child or a marriage edge, so the format is behind the review gate:
#: ``_project_records`` dispatches it to ``_project_chronicle_records`` before
#: importing any fact type, which yields the subject's dated person fact plus
#: ``CandidateFact`` rows and never a ``ParentChildFact``/``MarriageFact``.
#: Registration alone therefore cannot create an edge (D208).
register_parser(DocumentFormat.CHRONICLE, _parse_chronicle_records)
