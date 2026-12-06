"""The CHRONICLE narrative index layout (M082/S01).

``docs/vital_record_formats.md`` measures the village-chronicle compilations:
narrative documents whose rows state a person in **given-first** order
followed by their ``born`` event, e.g.::

    Testdorf village chronicle, 1880-1920

    Anna Mustermann, born 12 Oct 1888 in Testdorf, son of Johann Mustermann
    and Maria Weber
    Johann Adler, born 3 Mar 1890 in Alt Arcis, son of Georg Adler and Anna
    Kessler

The row anchor is distinct from the PROSE layout's ``Surname, Given`` comma
form (:mod:`odessa_tool.parsers_prose_spouse_land`): a chronicle row prints
``Given Surname`` with **no comma** between the name tokens, then ``, born``.
Because the anchor shape is disjoint, a PROSE obituary row never matches the
chronicle grammar and stays PROSE.  Names are compared verbatim only -- the
``_NAME_TOKEN`` shape is reused from ``parsers_prose_spouse_land`` and nothing
here fuzzy-matches two spellings (INV-02).

The module ships two layers.  :func:`detect_chronicle_layout` is **detection
only** and answers content-only (the URL never selects a layout); it never
imports ``DocumentFormat`` from ``non_bessarabian`` -- that would be a
circular import at wiring time, so the module names its own candidate
``format`` string, mirroring :data:`odessa_tool.parsers_war.WAR_FORMAT`.

Alongside detection it ships the **persons-and-edges row model**
(:class:`ChroniclePerson`, :class:`ChronicleEdge`, :class:`ChronicleRecord`)
and the shared cell/name/date helpers that the narrative-row grammar
(:func:`parse_chronicle_records`, M082/S02/T02) builds on.  A record carries
the identities the row states and the relationships it proposes -- never a
graph mutation -- so the review/projection seam owns every relationship claim
(D208), exactly as the PROSE/SPOUSE/LAND and WAR rows do.

``None`` on any field means "the row did not state it", never "the source was
blank"; no value is repaired and two spellings are never compared by
similarity (INV-02).

Wiring (S03 owns it)
--------------------
Nothing here is wired into the crawl by this module.  The pieces, in order:

1. **Detection claims a chronicle document ahead of the generic PROSE
   fallback.**  ``non_bessarabian._detect_with_satellite_parsers`` must consult
   :func:`detect_chronicle_layout` before its final ``return core``, so a
   document whose core classification would be ``PROSE``/``OTHERH``/``UNKNOWN``
   is claimed as ``CHRONICLE`` while a definitive register family is never
   re-bucketed (R118).
2. **Register the parser.**  ``non_bessarabian.register_parser`` gets a
   format-dispatching adapter that turns :func:`detect_chronicle_layout`'s
   refusals into ``ParsingRefusal(reason)`` rows.  Until that happens a
   detected-but-unparsed CHRONICLE document resolves to
   ``no-parser-registered`` -- the designed intermediate state (MEM1209).
3. **Bump ``non_bessarabian.PARSER_VERSION``.**  The parsed-document cache
   keys on that value, so the bump is what lets the new detection ever see a
   document cached under an earlier classification.

Fail-closed refusals (document-deterministic, therefore cacheable):

* ``chronicle-layout-unreadable`` -- not enough given-first ``born`` rows to
  trust the grammar (the all-or-nothing floor the other parsers set);
* ``chronicle-layout-ambiguous`` -- the document also carries a recognized
  columnar table header, a mixed narrative+table compilation whose section
  boundaries this module cannot establish;
* ``chronicle-row-unreliable`` -- the layout was trusted but no row parsed
  into a usable record (the parser and the detector have drifted, or the
  rows state no identity): never a silently-empty document.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from .months import MONTH_NAME_RE

logger = logging.getLogger("odessa")

#: The candidate ``format`` string.  Mirrors ``WAR_FORMAT``: the module names
#: its own bucket value rather than importing the enum from
#: ``non_bessarabian`` (which imports this module at wiring time).
CHRONICLE_FORMAT = "CHRONICLE"

#: The document does not state enough given-first ``born`` rows to be read.
REFUSAL_CHRONICLE_LAYOUT = "chronicle-layout-unreadable"
#: The document mixes chronicle rows with a columnar table header.
REFUSAL_CHRONICLE_AMBIGUOUS = "chronicle-layout-ambiguous"
#: The layout was trusted but no row parsed into a usable record -- the
#: parser and the detector have drifted, or the rows state no identity.
REFUSAL_CHRONICLE_ROW = "chronicle-row-unreliable"

#: The fewest chronicle rows a document must state before the grammar is
#: trusted.  Mirrors ``parsers_prose_spouse_land._MIN_PROSE_ROWS``: the floor
#: is what makes the shape evidence of a grammar rather than coincidence.
_MIN_CHRONICLE_ROWS = 3

#: A name token: capitalized start, no whitespace.  Identical in intent to
#: ``parsers_prose_spouse_land._NAME_TOKEN`` -- names are validated verbatim,
#: never fuzzy-matched (INV-02).
_NAME_TOKEN = r"[A-ZÀ-Ý][\wÀ-ÿ'’.\-]+"

#: The chronicle row anchor: a **given-first** full name (two or three
#: capitalized tokens with **no comma between them**), then ``, born``
#: (case-insensitive).  This is disjoint from PROSE's ``Surname, Given``
#: comma anchor, so a PROSE obituary row never matches.
_CHRONICLE_ROW_RE = re.compile(
    rf"^(?P<name>{_NAME_TOKEN}(?:\s+{_NAME_TOKEN}){{1,2}})\s*,\s*(?i:born)\b"
)


@dataclass(frozen=True)
class ChronicleDetection:
    """A content-sniffed answer: the format, where its first row sits, why not."""

    format: str | None
    header_line_index: int | None = None
    reason: str | None = None


def detect_chronicle_layout(text: str | None) -> ChronicleDetection:
    """Classify a document as the CHRONICLE narrative index, or refuse by name.

    Content only: the URL never selects a layout.

    * no text -> ``empty-document`` (the name WAR/PSL reuse);
    * fewer than :data:`_MIN_CHRONICLE_ROWS` given-first ``born`` rows ->
      ``chronicle-layout-unreadable``;
    * enough rows **and** a recognized columnar table header elsewhere in the
      front matter -> ``chronicle-layout-ambiguous``: a mixed
      narrative+table compilation whose section boundaries cannot be
      established;
    * otherwise -> ``format="CHRONICLE"`` with ``header_line_index`` pointing
      at the first matching row (the title line is skipped, since the scan
      reports the first *row*, not the first non-blank line).
    """
    if not text or not text.strip():
        return ChronicleDetection(format=None, reason="empty-document")

    from .non_bessarabian import _HEADER_SCAN_LINES, _is_columnar_line

    lines = text.splitlines()
    row_indexes = [
        index for index, line in enumerate(lines) if _CHRONICLE_ROW_RE.match(line)
    ]
    if len(row_indexes) < _MIN_CHRONICLE_ROWS:
        return ChronicleDetection(format=None, reason=REFUSAL_CHRONICLE_LAYOUT)

    # A mixed compilation prints a fixed-width table header too; the row kind
    # (narrative sentence vs. table cell) would be a guess, so refuse by name.
    for line in lines[:_HEADER_SCAN_LINES]:
        if _is_columnar_line(line):
            return ChronicleDetection(
                format=None, reason=REFUSAL_CHRONICLE_AMBIGUOUS
            )

    return ChronicleDetection(
        format=CHRONICLE_FORMAT, header_line_index=row_indexes[0]
    )


def is_chronicle_document(text: str | None) -> bool:
    """Does this document belong to the CHRONICLE layout read here?

    Mirrors ``is_war_document`` / ``is_psl_document``.
    """
    return detect_chronicle_layout(text).format is not None


# ---------------------------------------------------------------------------
# The persons-and-edges row model
# ---------------------------------------------------------------------------


class ChronicleRefusal(Exception):
    """A document-deterministic refusal, mirroring ``PSLRefusal``/``WarRefusal``.

    The reason names a property of the document, so the same bytes always
    refuse the same way and the answer is cacheable.
    """

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class ChroniclePerson:
    """One identity a row states, with the data the same row states for it.

    ``role`` is the row's own relation label (``"person"`` for the row's
    anchor, ``"parent"`` for a named parent, ``"spouse"`` for a named
    spouse) -- never inferred from the name.  ``sex`` is likewise the row's
    own statement: an explicit ``son``/``daughter`` word states it; a name
    never does (D-14).  ``birth_date`` keeps the clause verbatim; ``None``
    means "the row did not state it", never "the source was blank".
    """

    name: str
    role: str
    sex: str | None = None
    birth_date: str | None = None
    birth_place: str | None = None


@dataclass(frozen=True)
class ChronicleEdge:
    """One relationship a row states, anchored on one of its endpoints.

    ``kind`` is ``"parent-child"`` or ``"marriage"``.  For a parent-child
    edge ``anchor`` is the parent the row names and ``relative`` is the
    child (the row's own anchor person); for a marriage ``anchor`` is the
    row's subject and ``relative`` the named spouse (``role="spouse"`` is
    direction-free, as the review-gate vocabulary requires).  Each side's
    stated data travels with the edge so the gates and the review candidate
    can judge both endpoints without re-reading the row; absence stays
    ``None``.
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
class ChronicleRecord:
    """One record as the layout states it: persons, edges and provenance.

    ``kind`` summarizes what the row stated: ``"parent-child"`` when it
    proposed at least one parent-child edge, ``"marriage"`` when it proposed
    a marriage, ``"birth"`` when it stated the anchor's own birth but no
    relationship, and ``"person"`` when it stated a name only.  ``raw_line``
    is the record's own verbatim source line -- the record's honest evidence
    granularity.  ``notes`` holds the INV-03 rejection codes; they are
    name-free and never written to a log line.
    """

    row_index: int
    raw_line: str
    kind: str
    persons: tuple[ChroniclePerson, ...] = ()
    edges: tuple[ChronicleEdge, ...] = ()
    notes: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# Shared cell helpers
# ---------------------------------------------------------------------------

#: The year a stated date carries.  Four digits with no adjacent digit;
#: 1400-2099 covers every year the corpus prints (mirrors ``parsers_war``).
_YEAR_RE = re.compile(r"(?<!\d)(1[4-9]\d\d|20\d\d)(?!\d)")

#: A leading date in the ``born`` clause: a day+month+year, a month+year, or
#: a bare year.  The month vocabulary is shared with the sanity layer
#: (``months.MONTH_NAME_RE``) so English abbreviations and German spellings
#: (``Mai``, ``Okt``, ``März``) never drift apart.
_LEADING_DATE_RE = re.compile(
    rf"^\s*(?P<date>"
    rf"(?:\d{{1,2}}\s+{MONTH_NAME_RE}\.?\s+\d{{4}}"
    rf"|{MONTH_NAME_RE}\.?\s+\d{{4}}"
    rf"|\d{{4}}(?!\d)))",
    re.IGNORECASE,
)

#: A leading place: ``in <place>`` bounded by ``,``/``;``/end-of-line.  The
#: separator itself is left unconsumed so the caller keeps the relation
#: clause intact.
_LEADING_PLACE_RE = re.compile(r"^\s*(?i:in)\s+(?P<place>.+?)(?=\s*[,;]|$)")


def _clean_cell(cell: str | None) -> str:
    """A cell with runs of whitespace collapsed and the ends trimmed."""
    return " ".join((cell or "").split())


def _year_text(value: str | None) -> str | None:
    """The four-digit year a stated cell carries, verbatim, or ``None``."""
    if not value:
        return None
    match = _YEAR_RE.search(value)
    return match.group(1) if match else None


def _year_int(value: str | None) -> int | None:
    """A stated date's four-digit year as an ``int``, or ``None``."""
    year = _year_text(value)
    return int(year) if year else None


def _usable_given_first_name(name: str | None) -> bool:
    """Is this a given-first name two identity parts can be read from?

    Reuses ``extraction._looks_like_name`` (capitalised start, no digits, no
    runs of spaces, a bounded word count) and ``split_full_name``: a bare
    given name, a surname alone or a digit-swept cell names nobody.  Unlike
    the PROSE anchor, the chronicle row prints **no comma** between the name
    tokens, so a comma form is never this layout's anchor.  Nothing is
    repaired and no two spellings are compared (INV-02).
    """
    from .extraction import _looks_like_name, split_full_name

    cleaned = _clean_cell(name)
    if not cleaned or not _looks_like_name(cleaned):
        return False
    if "," in cleaned:
        return False
    given, surname = split_full_name(cleaned)
    return bool(given and surname)


def _split_name(name: str) -> tuple[str, str]:
    """Split a verbatim given-first name through extraction's helper."""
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


def _parse_born_clause(
    rest: str,
) -> tuple[str | None, str | None, str]:
    """Split the text after ``, born`` into date, place and relation remainder.

    Returns ``(birth_date, birth_place, relation_rest)``, each verbatim where
    stated and ``None`` where the row did not state it.  ``relation_rest`` is
    the clause the parentage/marriage grammar reads next, with the leading
    separator stripped; a row that states neither date nor place returns the
    whole text as ``relation_rest`` so nothing is silently dropped.

    No date is invented: a bare year stays a bare year and a no-place row
    keeps ``birth_place=None`` rather than inheriting a village from the
    document title (INV-01).
    """
    text = (rest or "").strip()
    birth_date: str | None = None
    date_match = _LEADING_DATE_RE.match(text)
    if date_match:
        birth_date = _clean_cell(date_match.group("date"))
        text = text[date_match.end():].strip()

    birth_place: str | None = None
    place_match = _LEADING_PLACE_RE.match(text)
    if place_match:
        birth_place = _clean_cell(place_match.group("place"))
        text = text[place_match.end():]

    relation_rest = text.lstrip(" \t,;").strip()
    return birth_date, birth_place, relation_rest
