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

Wiring (S03)
------------
The registry adapter now lives here and is consumed by ``non_bessarabian``:
:func:`parse_chronicle_document` is the ``parse_*_document`` wrapper and
:func:`records_as_parsed` the flat ``ParsedRecord`` conversion, so the pieces,
in order, are now:

1. **Detection claims a chronicle document ahead of the generic PROSE
   fallback.**  ``non_bessarabian._detect_with_satellite_parsers`` consults
   :func:`detect_chronicle_layout` before its final ``return core``, so a
   document whose core classification would be ``PROSE``/``OTHERH``/``UNKNOWN``
   is claimed as ``CHRONICLE`` while a definitive register family is never
   re-bucketed (R118).
2. **The parser is registered.**  ``non_bessarabian.register_parser`` owns a
   format-dispatching adapter (:func:`parse_chronicle_document` through
   :func:`records_as_parsed`) that turns this module's refusals into
   ``ParsingRefusal(reason)`` rows, and the projection seam turns the flat
   rows into a dated ``PersonFact`` plus review-gated candidate facts -- never
   a graph edge (D208).
3. **``non_bessarabian.PARSER_VERSION`` is bumped** alongside the
   registration.  The parsed-document cache keys on that value, so the bump is
   what lets the new detection ever see a document cached under an earlier
   classification.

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

#: The adapter/cache shape version.  Mirrors ``parsers_war.PARSER_VERSION``: the
#: parsed-document cache keys on this value, so a shape change here must bump it.
PARSER_VERSION = "1"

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


@dataclass(frozen=True)
class ChronicleDocument:
    """A parsed document: its records and cache-relevant provenance.

    Mirrors :class:`odessa_tool.parsers_war.WarDocument`: ``records`` is empty
    exactly when ``refusal_reason`` is set, so a half-emitted record set is
    never observable.  ``header_line_index`` is the detector's first-row
    position (provenance only; the URL never selects the layout).
    """

    records: tuple[ChronicleRecord, ...] = ()
    refusal_reason: str | None = None
    header_line_index: int | None = None
    document_url: str = ""
    parser_version: str = PARSER_VERSION

    @property
    def named_person_count(self) -> int:
        """How many person mentions the document states (not distinct people)."""
        return sum(len(record.persons) for record in self.records)

    @property
    def edge_count(self) -> int:
        """How many relationship edges the document states after the gates."""
        return sum(len(record.edges) for record in self.records)


# ---------------------------------------------------------------------------
# Shared cell helpers
# ---------------------------------------------------------------------------

#: The year a stated date carries.  Four digits with no adjacent digit;
#: 1400-2099 covers every year the corpus prints (mirrors ``parsers_war``).
#: The outer capture group stays group 1 so ``_year_text`` can read it and the
#: marriage grammar can embed the same pattern under its own named group.
_YEAR = r"(?<!\d)((?:1[4-9]\d\d|20\d\d))(?!\d)"
_YEAR_RE = re.compile(_YEAR)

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


# ---------------------------------------------------------------------------
# The narrative-row grammar
# ---------------------------------------------------------------------------

#: A given-first chronicle name: one to three capitalized tokens with no
#: comma between them.  Greedy up to three, but a following ``and``/``in``
#: starts a lowercase token so the match stops at the name.
_CHRONICLE_NAME = rf"{_NAME_TOKEN}(?:\s+{_NAME_TOKEN}){{0,2}}"

#: A parentage clause: ``son of X`` / ``daughter of X and Y``.  The relation
#: word states the row anchor's own sex; each named parent is a person, and
#: the clause proposes one parent-child edge per usable name.
_PARENTAGE_RE = re.compile(
    rf"\b(?P<word>(?i:son)|(?i:daughter))\s+(?i:of)\s+"
    rf"(?P<parent1>{_CHRONICLE_NAME})"
    rf"(?:\s+(?i:and)\s+(?P<parent2>{_CHRONICLE_NAME}))?"
)

#: A marriage clause: ``married Z`` with an optional ``in YYYY``.  The
#: direction-free edge is anchored on the row's own subject.
_MARRIAGE_RE = re.compile(
    rf"\b(?i:married)\s+(?P<spouse>{_CHRONICLE_NAME})"
    rf"(?:\s+(?i:in)\s+(?P<year>{_YEAR}))?"
)


def _person_for_gate(
    name: str,
    index: int,
    *,
    birth_date: str | None = None,
    birth_place: str | None = None,
    sex: str | None = None,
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
        id=f"chronicle-gate-{index}",
        primary_given=given,
        primary_surname=surname,
        sex=sex,
        birth_year=_year_text(birth_date),
        birth_place=birth_place,
    )


def _gate_parent_child(edge: ChronicleEdge, index: int) -> str | None:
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
        return "chronicle-parent-child-endpoints-are-one-identity"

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
    return f"chronicle-parent-child-chronology: {violation.reason}"


def _gate_marriage(edge: ChronicleEdge, index: int) -> str | None:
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
        return "chronicle-marriage-endpoints-are-one-identity"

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
        return f"chronicle-marriage-sex: {violation.reason}"
    violation = check_marriage(anchor, relative, _year_text(edge.event_date))
    if violation is not None:
        return f"chronicle-marriage-chronology: {violation.reason}"
    return None


def _apply_gates(
    edges: tuple[ChronicleEdge, ...], row_index: int
) -> tuple[tuple[ChronicleEdge, ...], tuple[str, ...]]:
    """Run every proposed edge through the INV-03 gates.

    Returns the surviving edges and one name-free code per rejected edge.  A
    rejection never removes a person: the caller keeps ``persons`` verbatim,
    which is INV-03's "a failed check rejects the edge, never the person".
    """
    kept: list[ChronicleEdge] = []
    notes: list[str] = []
    for offset, edge in enumerate(edges):
        index = row_index * 10 + offset
        if edge.kind == "parent-child":
            reason = _gate_parent_child(edge, index)
        elif edge.kind == "marriage":
            reason = _gate_marriage(edge, index)
        else:  # pragma: no cover - the parser only builds the two kinds
            reason = f"chronicle-unknown-edge-kind: {edge.kind}"
        if reason is None:
            kept.append(edge)
        else:
            notes.append(reason)
    return tuple(kept), tuple(notes)


def parse_chronicle_records(text: str | None) -> tuple[ChronicleRecord, ...]:
    """Read a village-chronicle narrative index into persons-and-edges records.

    Each record is one line whose anchor is a **given-first** full name (no
    comma between the name tokens) followed by ``, born``.  The ``born``
    clause states the anchor's birth date/place and may carry two relation
    phrases:

    * ``son of``/``daughter of X`` (optionally ``and Y``) -> one parent-child
      edge per usable named parent, anchored on the parent with the anchor's
      stated birth data on the child side; the relation word states the
      anchor's sex (``son`` -> ``M``, ``daughter`` -> ``F``);
    * ``married Z`` (optionally ``in YYYY``) -> one direction-free marriage
      edge anchored on the subject, carrying the stated marriage year.

    Every named person stays in :attr:`ChronicleRecord.persons` (deduped by
    casefold name); every proposed edge runs through the INV-03 gates, so a
    rejected edge is dropped and recorded as a name-free note while the
    person stays.

    Detection runs **first** (the S02->S03 boundary): a text the detector
    does not classify as CHRONICLE refuses with the detector's own reason
    (``chronicle-layout-unreadable`` or ``chronicle-layout-ambiguous``), so a
    PROSE obituary is never re-bucketed here.  Detection also guarantees the
    row floor; an empty record set therefore means the parser and detector
    have drifted and refuses with ``chronicle-row-unreliable`` rather than
    emitting a half-read document.
    """
    detection = detect_chronicle_layout(text)
    if detection.format is None:
        raise ChronicleRefusal(detection.reason or REFUSAL_CHRONICLE_LAYOUT)

    records: list[ChronicleRecord] = []
    for index, line in enumerate(text.splitlines()):
        match = _CHRONICLE_ROW_RE.match(line)
        if match is None:
            continue
        anchor_name = _clean_cell(match.group("name"))
        if not _usable_given_first_name(anchor_name):
            continue

        birth_date, birth_place, relation_rest = _parse_born_clause(
            line[match.end():]
        )

        anchor_sex: str | None = None
        parent_names: list[str] = []
        spouse_name: str | None = None
        marriage_year: str | None = None

        parentage = _PARENTAGE_RE.search(relation_rest)
        if parentage is not None:
            anchor_sex = "M" if parentage.group("word").lower() == "son" else "F"
            for group in ("parent1", "parent2"):
                parent_name = _clean_cell(parentage.group(group) or "")
                if parent_name and _usable_given_first_name(parent_name):
                    parent_names.append(parent_name)

        marriage = _MARRIAGE_RE.search(relation_rest)
        if marriage is not None:
            candidate = _clean_cell(marriage.group("spouse") or "")
            if candidate and _usable_given_first_name(candidate):
                spouse_name = candidate
                marriage_year = marriage.group("year") or None

        persons: list[ChroniclePerson] = []
        seen_names: set[str] = set()

        def add_person(
            name: str,
            role: str,
            sex: str | None = None,
            stated_birth_date: str | None = None,
            stated_birth_place: str | None = None,
        ) -> None:
            key = name.casefold()
            if key in seen_names:
                return
            seen_names.add(key)
            persons.append(
                ChroniclePerson(
                    name=name,
                    role=role,
                    sex=sex,
                    birth_date=stated_birth_date,
                    birth_place=stated_birth_place,
                )
            )

        add_person(anchor_name, "person", anchor_sex, birth_date, birth_place)
        for parent_name in parent_names:
            add_person(parent_name, "parent")
        if spouse_name is not None:
            add_person(spouse_name, "spouse")

        proposed_edges: list[ChronicleEdge] = []
        for parent_name in parent_names:
            proposed_edges.append(
                ChronicleEdge(
                    kind="parent-child",
                    role="parent",
                    anchor=parent_name,
                    relative=anchor_name,
                    relative_birth_date=birth_date,
                    relative_birth_place=birth_place,
                    relative_sex=anchor_sex,
                )
            )
        if spouse_name is not None:
            proposed_edges.append(
                ChronicleEdge(
                    kind="marriage",
                    role="spouse",
                    anchor=anchor_name,
                    relative=spouse_name,
                    anchor_birth_date=birth_date,
                    anchor_birth_place=birth_place,
                    anchor_sex=anchor_sex,
                    event_date=marriage_year,
                )
            )

        edges, notes = _apply_gates(tuple(proposed_edges), index)
        proposed_kinds = {edge.kind for edge in proposed_edges}
        kind = (
            "parent-child"
            if "parent-child" in proposed_kinds
            else "marriage"
            if "marriage" in proposed_kinds
            else "birth"
            if birth_date or birth_place
            else "person"
        )
        records.append(
            ChronicleRecord(
                row_index=index,
                raw_line=line.rstrip(),
                kind=kind,
                persons=tuple(persons),
                edges=edges,
                notes=notes,
            )
        )

    if not records:
        raise ChronicleRefusal(REFUSAL_CHRONICLE_ROW)
    # Per-document observability, names never included: the counts say how
    # much the grammar read; the verbatim rows stay in the document for a
    # human.
    logger.debug(
        "chronicle: %d record(s), %d edge(s) kept",
        len(records),
        sum(len(record.edges) for record in records),
    )
    return tuple(records)


# ---------------------------------------------------------------------------
# The registry adapter (M082/S03/T01)
# ---------------------------------------------------------------------------


def parse_chronicle_document(
    text: str | None, url: str = ""
) -> ChronicleDocument:
    """Detect and parse one village-chronicle document into persons and edges.

    ``url`` is provenance only; it never selects a layout.  Every failure path
    returns an empty record set with a named refusal:

    * detection's own reasons (``empty-document``,
      ``chronicle-layout-unreadable``, ``chronicle-layout-ambiguous``);
    * the row grammar's reason (``chronicle-row-unreliable``);
    * a parser that raises anything else is ``parser-error`` and contributes no
      records -- a half-emitted record set is never trusted.
    """
    detection = detect_chronicle_layout(text)
    if detection.format is None:
        return ChronicleDocument(
            records=(),
            refusal_reason=detection.reason or REFUSAL_CHRONICLE_LAYOUT,
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    try:
        records = parse_chronicle_records(text)
    except ChronicleRefusal as exc:
        logger.debug(
            "chronicle parser refused: url=%s reason=%s", url, exc.reason
        )
        return ChronicleDocument(
            records=(),
            refusal_reason=exc.reason,
            header_line_index=detection.header_line_index,
            document_url=url,
        )
    except Exception as exc:  # fail closed: a broken parser is a refusal
        logger.warning(
            "chronicle parser failed: url=%s error=%s",
            url,
            type(exc).__name__,
        )
        return ChronicleDocument(
            records=(),
            refusal_reason="parser-error",
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    logger.debug(
        "chronicle parsed: url=%s records=%d edges=%d",
        url,
        len(records),
        sum(len(record.edges) for record in records),
    )
    return ChronicleDocument(
        records=records,
        refusal_reason=None,
        header_line_index=detection.header_line_index,
        document_url=url,
    )


def records_as_parsed(
    document: ChronicleDocument,
) -> tuple[ParsedRecord, ...]:
    """The document's records in the format-neutral ``ParsedRecord`` shape.

    The registry seam consumes ``non_bessarabian.ParsedRecord`` rows.  This is
    a **records-only** conversion: it cannot express "this row is about a
    couple", so the projection must be dispatched to the CHRONICLE branch of
    ``non_bessarabian._project_records`` rather than the generic fact import
    -- a ``kind="parent-child"``/``kind="marriage"`` row is a review
    candidate, never a graph edge (D208).

    Per :class:`ChronicleRecord` it emits:

    * one anchor row (``role="person"``) carrying the row's own birth data and
      sex; ``kind="birth"`` when it states a birth, else ``kind="person"``;
    * one ``kind="parent-child"`` row per surviving parent edge -- the parent
      is ``name``, the child is ``child``, and the child's stated birth travels
      with the row;
    * one ``kind="marriage"`` row for the surviving marriage edge -- the row
      subject is ``name``, the spouse is ``spouse`` and the marriage year is
      ``event_date``.

    Every row keeps the record's ``row_index`` and verbatim ``raw_line`` so a
    projection can cite the source line.
    """
    from .non_bessarabian import ParsedRecord

    rows: list[ParsedRecord] = []
    for record in document.records:
        anchor = next(
            (person for person in record.persons if person.role == "person"),
            None,
        )
        if anchor is not None:
            states_birth = bool(anchor.birth_date or anchor.birth_place)
            rows.append(
                ParsedRecord(
                    row_index=record.row_index,
                    raw_line=record.raw_line,
                    role="person",
                    kind="birth" if states_birth else "person",
                    name=anchor.name,
                    sex=anchor.sex,
                    birth_date=anchor.birth_date,
                    birth_place=anchor.birth_place,
                )
            )

        for edge in record.edges:
            if edge.kind == "parent-child":
                rows.append(
                    ParsedRecord(
                        row_index=record.row_index,
                        raw_line=record.raw_line,
                        role="parent",
                        kind="parent-child",
                        name=edge.anchor,
                        child=edge.relative,
                        birth_date=edge.relative_birth_date,
                        birth_place=edge.relative_birth_place,
                    )
                )
            elif edge.kind == "marriage":
                rows.append(
                    ParsedRecord(
                        row_index=record.row_index,
                        raw_line=record.raw_line,
                        role="spouse",
                        kind="marriage",
                        name=edge.anchor,
                        spouse=edge.relative,
                        event_date=edge.event_date,
                    )
                )

    return tuple(rows)
