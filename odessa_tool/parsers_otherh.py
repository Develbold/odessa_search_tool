"""The ``OTHERH`` bucket's one-off layouts that have a grammar (M071/S01).

``docs/vital_record_formats.md`` measured the ``OTHERH`` bucket as "~25
mutually incompatible layouts across 31 documents" and the survey's own
conclusion was "I would not build for any of these" -- except the layouts a
real grammar can be written for.  Two of them are read here, each with its
own column geometry:

* **glueckbm** -- ``stpete/gluc/link/glueckbm.txt``'s six-band
  parent-and-couple index (``FATHER (GROOM) / MOTHER (BRIDE) / CHILD
  (MARRIAGE) / DATE / PLACE / SOURCE``).  Its grammar was landed in
  ``non_bessarabian.py`` by M055/S04; this module **reuses that one
  implementation** (lazily, so the import graph stays acyclic) instead of
  copying it, and adds the persons-and-edges view plus the INV-03 gates.
  There is one home for the glueckbm column grammar and it is still
  ``non_bessarabian._parse_glueckbm_records``.
* **kobbess** -- the GRHS *Koblenz Exodus Questionaires for Bessarabian*
  husband/wife index (``bess/koblenz/link/kobbess{1,2,3}.txt``, ~8.4k
  records per file).  This is the survey's "husband/wife index where each
  record is two lines": a husband line at column 0 and an indented wife line
  beneath it, under a two-line header::

      Husband Last, First               Born    Birthplace     Film Film/It   Village     Remarks
       Wife Last, First                  Born   Birthplace

  Each line states its own person's birth year and birthplace, so the row
  states two persons and (when both are nameable) one marriage.  The
  geometry is its own: the hybrid splitter's cuts come from the *husband*
  header, and the wife line reads the same fixed-width bands with its own
  one-space indent absorbed by the name band.

What a record emits
-------------------
Every record carries :attr:`OtherHRecord.persons` (the identities the row
states, with their own vitals and the column-stated sex) and
:attr:`OtherHRecord.edges` (the relationships the row states:
``parent-child`` for a glueckbm birth row, ``marriage`` for a glueckbm
marriage row or a kobbess couple record).  That is the parsers' whole
output: persons and edges, never a graph mutation.

Relationship edges are **review-gated** (D208).  ``SPOUSE``, ``Sterbhagen`` and
``OTHERH`` are the three relationship formats whose edges may not reach the
graph before a human accepts them, and :func:`project_otherh_document`
therefore projects them into
:class:`~odessa_tool.candidate_facts.CandidateFact` rows.  A person's own
vitals are not a relationship claim, so a kobbess person fact *is* a fact --
but only for the layout whose row is about that person (see below).

INV-03 at parse time
--------------------
``sanity.py``'s contract is that a check only fires when the row states
enough data to be positive something is wrong, and that a failed check
rejects the **edge**, never the person.  Every edge built here runs through
the same chronological gates the crawl uses
(:func:`sanity.check_parent_child`, :func:`sanity.check_marriage`,
:func:`sanity.check_spouse_sex`) plus the structural self-edge rule, before
it is attached to a record:

* a rejected edge is dropped from :attr:`OtherHRecord.edges` and its reason
  is recorded in :attr:`OtherHRecord.notes` (the record's own wording --
  it is never logged, and the per-document DEBUG line carries counts only);
* every person the row named stays in :attr:`OtherHRecord.persons`, so a
  reviewer still sees them and the crawl still gets their fact;
* the graph-level topology gate (``PersonGraph.check_structural_integrity``)
  is applied later, when an accepted candidate is folded into the graph by
  ``crawl.apply_accepted_candidates`` -- a parser holds no graph and must
  not invent one to gate against.

Row-is-about-the-person vs row-is-about-a-relationship
------------------------------------------------------
A kobbess line *is* about its person: the husband line states the husband's
birth year and birthplace, so :func:`project_otherh_document` emits a
:class:`~odessa_tool.extraction.PersonFact` for the subject when the row
names them.  A glueckbm birth row is about a *relationship* -- its DATE and
PLACE are the child's birth as stated by the parent-child claim -- so its
birth data stays in the candidate's ``relative_birth_*`` fields (the M055
shape, docs section 71) and no person fact is minted from it.  This is why
``glueckbm`` keeps contributing zero person facts: the review gate's record
of the claim is the honest carrier, not a fact about a person whose identity
nobody has reviewed.

Fail-closed refusals
--------------------
Detection and parsing refuse by named, document-deterministic codes (the
same vocabulary ``non_bessarabian`` uses, so a cache entry and a per-document
log line do not change meaning when the wiring moves here):

* ``otherh-layout-unreadable`` -- the document is not one of the layouts
  this module reads (including the OTHERH bucket's other ~23 tables);
* ``glueckbm-columns-unreliable`` / ``glueckbm-sections-unreliable`` -- the
  glueckbm grammar's own refusals, passed through unchanged;
* ``kobbess-columns-unreliable`` -- the two-line table's bands could not be
  established (or no record states a nameable person);
* ``kobbess-sections-unreliable`` -- the document states more than one row
  grammar (a repeated header, or a standalone dashed section rule), so the
  row kind would be a guess.

Document-deterministic means cacheable: re-parsing the same bytes cannot
change the answer.

Nothing here is wired into detection or the crawl by this module: S06 owns
the registry integration (``registers.py`` / ``non_bessarabian.py``), and
:func:`parse_otherh_document` / :func:`project_otherh_document` are the two
entry points that wiring needs.  The wiring has four pieces, in this order:

1. **Detection claims the layouts before the role-pair refusal.**  A kobbess
document is classified ``UNKNOWN`` with the cacheable ``missing-roles``
reason today: its husband header names a ``Husband`` role without the
``Wife`` word on the same line (the wife header is indented, so it is not a
columnar line), and the role-pair rule refuses it before anything else looks
at it.  ``detect_document_format_details`` must therefore consult
:func:`detect_otherh_layout` ahead of that refusal, exactly as the glueckbm
signature is consulted today.
2. **A layout-dispatching parser** turns :func:`parse_otherh_document`'s
refusals into ``ParsingRefusal(reason)`` and its records into
``ParsedRecord`` rows via :func:`records_as_parsed`.
3. **The projection dispatches per layout.**  ``_project_records``'s OTHERH
branch must keep routing glueckbm to ``_project_glueckbm_candidates`` and
route kobbess to :func:`project_otherh_document` -- the two layouts carry
different rules (a kobbess line is about its person, a glueckbm row is about
a relationship), and the generic glueckbm projection would lose every
kobbess person fact.
4. **Bump ``non_bessarabian.PARSER_VERSION``.**  A kobbess document is
cached today under the ``missing-roles`` refusal, and a cache hit returns the
cached classification without re-sniffing, so the bump is what lets the new
detection ever see those documents.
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
#: cache keys on that value, and a kobbess document is cached today under the
#: ``missing-roles`` detection refusal, so a bump is what makes the cache
#: re-sniff them for the new layout.
PARSER_VERSION = "1"

#: ``CandidateFact.format`` carries the DocumentFormat value as a plain
#: string (D200 keeps candidate_facts stdlib-only), so the module names its
#: own bucket value rather than importing the enum from ``non_bessarabian``.
OTHERH_FORMAT = "OTHERH"

#: The bucket-level refusal: this module cannot read the table.  Identical to
#: ``non_bessarabian.REFUSAL_OTHERH_LAYOUT`` on purpose -- one vocabulary, so
#: moving the dispatch here cannot change what a cached refusal means.
REFUSAL_OTHERH_LAYOUT = "otherh-layout-unreadable"
#: The glueckbm grammar's refusals, passed through from its one home.
REFUSAL_GLUECKBM_COLUMNS = "glueckbm-columns-unreliable"
REFUSAL_GLUECKBM_SECTIONS = "glueckbm-sections-unreliable"
#: The two-line index's bands could not be established, or no record states a
#: nameable person (the all-or-nothing floor the other columnar parsers set).
REFUSAL_KOBBESS_COLUMNS = "kobbess-columns-unreliable"
#: The two-line index states more than one row grammar (a repeated header or
#: a standalone dashed section rule), so the row kind would be a guess.
REFUSAL_KOBBESS_SECTIONS = "kobbess-sections-unreliable"

#: Detection's refusal vocabulary.  These are ``non_bessarabian``'s own
#: reason strings, spelled identically so that moving the dispatch here cannot
#: give the same document a second name:
#: * ``ambiguous-header`` -- one document claims two different layouts;
#: * ``conflicting-headers`` -- the same layout's header appears twice (a
#:   section compilation whose sections this module cannot tell apart).
REFUSAL_AMBIGUOUS_HEADER = "ambiguous-header"
REFUSAL_CONFLICTING_HEADERS = "conflicting-headers"

#: The fewest non-blank record lines the two-line layout must show before its
#: data-derived gutters are trusted.  Mirrors ``registers._MIN_DATA_ROWS``:
#: five rows are what makes a column blank-in-every-row evidence of a gutter
#: rather than coincidence.
_MIN_KOBBESS_ROWS = 5

#: The four-digit year a birth cell states.  Deliberately the same narrow
#: shape ``non_bessarabian`` uses: a year is read, never repaired, and a cell
#: that states none ("?", "", "infant") yields ``None`` rather than ``0``.
_YEAR_RE = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")

#: A woman's or man's cell placeholder.  The index prints "?" when the
#: transcriber could not read the page; that is not a name and not a person.
_PLACEHOLDER_CELLS = frozenset({"?", "??", "-", "--", ""})

#: Header words that claim a kobbess table.  The husband header and the wife
#: header are separate lines, so detection requires both.
_KOBBESS_HUSBAND_WORDS = ("husband", "born")
_KOBBESS_WIFE_WORDS = ("wife", "born")


class OtherHLayout(str, Enum):
    """The OTHERH layouts this module has a grammar for."""

    GLUECKBM = "glueckbm"
    KOBBESS = "kobbess"


class OtherHRefusal(Exception):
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
class OtherHPerson:
    """One identity a row states, with the data the same row states for it.

    ``role`` is the document's own label for the cell (``"husband"``,
    ``"wife"``, ``"father"``, ``"mother"``, ``"child"``, ``"groom"``,
    ``"bride"``) -- never inferred from the name.  ``sex`` is likewise the
    column's statement (D-14: a labelled Husband/Wife/Father/Mother column
    states sex; the name text never does), so it is ``"M"``/``"F"`` or
    ``None`` when the layout's column says nothing.  ``birth_date`` keeps the
    cell verbatim (``"1855"``, ``"1888?"``); a field left ``None`` means the
    parser did not read it, never that the source was blank.
    """

    name: str
    role: str
    birth_date: str | None = None
    birth_place: str | None = None
    sex: str | None = None


@dataclass(frozen=True)
class OtherHEdge:
    """One relationship a row states, anchored on one of its endpoints.

    ``kind`` is ``"parent-child"`` or ``"marriage"``.  For a parent-child
    edge ``anchor`` is the parent named by a labelled Father/Mother column
    and ``relative`` is the child; for a marriage ``anchor``/``relative`` are
    the two spouses in the document's own order (``role="spouse"`` is
    direction-free, exactly as the review-gate vocabulary requires).

    Each side's birth data travels with the edge so the gates and the review
    candidate can judge both endpoints without re-reading the row.  A stated
    event date/place (a glueckbm marriage row's DATE/PLACE) lands in
    ``event_date``/``event_place``; a kobbess couple states no marriage date,
    so both stay ``None`` -- absence is honest.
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
class OtherHRecord:
    """One record as the layout states it: persons, edges and provenance.

    ``kind`` follows the review-gate vocabulary the other relationship
    parsers use (``"birth"`` for a glueckbm parent row, ``"marriage"`` for a
    couple, ``"person"`` for a kobbess line whose opposite cell names
    nobody).  ``raw_line`` is the record's own verbatim source text -- one
    row for glueckbm, the two-line block for kobbess (the record, not either
    line alone, is the honest granularity of a two-line claim).  ``notes``
    holds the INV-03 rejection reasons for edges this record proposed and
    the gates refused; the persons stay regardless.  A note quotes the
    record's own names (the record already carries them); it is never written
    to a log line.
    """

    row_index: int
    raw_line: str
    kind: str
    persons: tuple[OtherHPerson, ...] = ()
    edges: tuple[OtherHEdge, ...] = ()
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class OtherHDetection:
    """A content-sniffed answer: the layout, where its header sits, why not."""

    layout: OtherHLayout | None
    header_line_index: int | None = None
    #: The wife line's index for the two-line layout (its second header line).
    secondary_header_line_index: int | None = None
    reason: str | None = None


@dataclass(frozen=True)
class OtherHDocument:
    """A parsed document: its layout, records and cache-relevant provenance."""

    layout: OtherHLayout | None
    parser_version: str = PARSER_VERSION
    records: tuple[OtherHRecord, ...] = ()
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


def _is_columnar_line(line: str) -> bool:
    """Is this line shaped like a fixed-width table header?

    The same geometry ``non_bessarabian._is_columnar_line`` uses (column 0,
    at least three runs of two-or-more spaces) and no family keyword: each
    layout's own signature is the evidence.
    """
    from .registers import _SHEET_LABEL_LINE_RE

    if not line or line[0].isspace():
        return False
    if _SHEET_LABEL_LINE_RE.match(line):
        return False
    return len(re.findall(r" {2,}", line)) >= 3


def _is_kobbess_husband_header(low: str) -> bool:
    """Does this columnar line state the two-line index's husband header?

    The husband line names ``Husband`` and a ``Born`` column, and the wife
    header below it carries the rest of the signature.  A glueckbm header
    never carries either word, so the two layouts cannot be confused here.
    """
    return all(word in low for word in _KOBBESS_HUSBAND_WORDS)


def _is_kobbess_wife_header(low: str) -> bool:
    """Does this line state the two-line index's wife header?"""
    return all(word in low for word in _KOBBESS_WIFE_WORDS)


def _is_glueckbm_header(low: str) -> bool:
    """Does this columnar line state the glueckbm role triple?

    Delegated to ``non_bessarabian``'s own predicate so detection here can
    never drift from the grammar it hands the document to.  Imported lazily:
    the sibling module is the registry's home and may import this module at
    module scope once S06 wires it.
    """
    from .non_bessarabian import _is_glueckbm_header as predicate

    return predicate(low)


def detect_otherh_layout(text: str | None) -> OtherHDetection:
    """Classify an OTHERH document into one of the layouts read here.

    Content only: the URL never selects a layout.  The scan is bounded by
    ``non_bessarabian._HEADER_SCAN_LINES`` because every document in this
    bucket puts its header in its front matter.

    A document may name two layouts only if the kobbess wife header follows
    its husband header directly; anything else that claims a second layout
    is ``ambiguous-header`` and refuses rather than picking one.  The same
    layout's header twice is ``conflicting-headers`` -- the section
    compilation ``non_bessarabian`` already refuses with that word.  A
    columnar table no signature claims is *not* a refusal of detection in
    ``non_bessarabian`` -- it is the bucket -- but for this module it is
    ``otherh-layout-unreadable``: there is no grammar to run.
    """
    from .non_bessarabian import _HEADER_SCAN_LINES

    if not text or not text.strip():
        return OtherHDetection(layout=None, reason="empty-document")

    lines = text.splitlines()
    scan = lines[:_HEADER_SCAN_LINES]
    glueckbm: list[int] = []
    kobbess_husband: list[int] = []
    for index, line in enumerate(scan):
        if not _is_columnar_line(line):
            continue
        low = line.lower()
        if _is_glueckbm_header(low):
            glueckbm.append(index)
        elif _is_kobbess_husband_header(low):
            kobbess_husband.append(index)

    if glueckbm and kobbess_husband:
        return OtherHDetection(layout=None, reason=REFUSAL_AMBIGUOUS_HEADER)
    if len(glueckbm) > 1 or len(kobbess_husband) > 1:
        # The same layout twice is a section compilation, not an ambiguity
        # about which layout: ``non_bessarabian`` names that
        # ``conflicting-headers`` and this module keeps the same word.
        return OtherHDetection(layout=None, reason=REFUSAL_CONFLICTING_HEADERS)

    if glueckbm:
        return OtherHDetection(
            layout=OtherHLayout.GLUECKBM, header_line_index=glueckbm[0]
        )

    if kobbess_husband:
        husband_index = kobbess_husband[0]
        wife_index = None
        for index in range(husband_index + 1, min(husband_index + 3, len(lines))):
            candidate = lines[index]
            if not candidate.strip():
                continue
            if _is_kobbess_wife_header(candidate.lower()):
                wife_index = index
            break
        if wife_index is None:
            # The husband header alone does not state the second half of the
            # row grammar, so this table is not the two-line layout.
            return OtherHDetection(layout=None, reason=REFUSAL_OTHERH_LAYOUT)
        return OtherHDetection(
            layout=OtherHLayout.KOBBESS,
            header_line_index=husband_index,
            secondary_header_line_index=wife_index,
        )

    return OtherHDetection(layout=None, reason=REFUSAL_OTHERH_LAYOUT)


def is_otherh_document(text: str | None) -> bool:
    """Does this document belong to one of the layouts read here?"""
    return detect_otherh_layout(text).layout is not None


# ---------------------------------------------------------------------------
# Shared cell helpers
# ---------------------------------------------------------------------------


def _clean_cell(cell: str | None) -> str:
    """A cell with runs of whitespace collapsed and the ends trimmed."""
    return " ".join((cell or "").split())


def _is_placeholder(cell: str) -> bool:
    """Is this cell the transcriber's unreadable-page placeholder?"""
    return cell.strip() in _PLACEHOLDER_CELLS


def _stated_year(birth_date: str | None) -> str | None:
    """The four-digit year a stated birth cell carries, or ``None``."""
    if not birth_date:
        return None
    match = _YEAR_RE.search(birth_date)
    return match.group(1) if match else None


def _cell_birth_place(cell: str | None) -> str | None:
    """A birthplace cell as a place, or ``None`` when it states none."""
    place = _clean_cell(cell)
    if not place or _is_placeholder(place) or set(place) <= {"?", " ", "-"}:
        return None
    return place


def _name_from_cell(cell: str | None) -> str | None:
    """A name cell as an identity-usable ``Surname, Given`` name, or ``None``.

    Every layout here prints names in that one form.  The check reuses
    ``extraction._looks_like_name`` (capitalised start, no digits, no runs of
    spaces, a bounded word count) and then requires ``split_full_name`` to
    yield both parts: a bare surname, a single truncated letter, a
    descriptor ("stillborn son") or a crossing-out marker names nobody, and
    an endpoint that cannot become a node is not a claim.  Nothing is
    repaired and no two spellings are compared (INV-02).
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
        id=f"otherh-gate-{index}",
        primary_given=given,
        primary_surname=surname,
        sex=sex,
        birth_year=_stated_year(birth_date),
        birth_place=birth_place,
    )


def _split_name(name: str) -> tuple[str, str]:
    """Split a verbatim ``Surname, Given`` name through extraction's helper."""
    from .extraction import split_full_name

    return split_full_name(name)


def _gate_parent_child(edge: OtherHEdge, index: int) -> str | None:
    """The INV-03 rejection reason for one parent-child edge, or ``None``.

    The self-edge rule fires first: a row whose two cells resolve to one
    identity states no relationship a reviewer could accept.  Then the same
    chronological check the crawl uses (``sanity.check_parent_child``), which
    only fires when both sides' years are known -- absence of evidence is
    never treated as evidence of a bad edge.
    """
    from .sanity import check_parent_child

    parent_identity = _identity_of(edge.anchor)
    child_identity = _identity_of(edge.relative)
    if parent_identity is not None and parent_identity == child_identity:
        return "otherh-parent-child-endpoints-are-one-identity"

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
    return f"otherh-parent-child-chronology: {violation.reason}"


def _gate_marriage(edge: OtherHEdge, index: int) -> str | None:
    """The INV-03 rejection reason for one marriage edge, or ``None``.

    Same shape as the parent-child gate: one identity on both sides states
    no marriage, then ``sanity.check_spouse_sex`` and
    ``sanity.check_marriage`` run against the years the row states.  A
    couple whose row states no marriage year passes ``check_marriage`` by
    construction -- ``None`` is "not read", not "implausible".
    """
    from .sanity import check_marriage, check_spouse_sex

    anchor_identity = _identity_of(edge.anchor)
    relative_identity = _identity_of(edge.relative)
    if anchor_identity is not None and anchor_identity == relative_identity:
        return "otherh-marriage-endpoints-are-one-identity"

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
        return f"otherh-marriage-sex: {violation.reason}"
    violation = check_marriage(anchor, relative, _stated_year(edge.event_date))
    if violation is not None:
        return f"otherh-marriage-chronology: {violation.reason}"
    return None


def _identity_of(name: str):
    """The INV-02 identity key of a verbatim name, or ``None`` when unusable."""
    given, surname = _split_name(name)
    if not given or not surname:
        return None
    return _identity(given, surname)


def _apply_gates(
    persons: Sequence[OtherHPerson],
    edges: Sequence[OtherHEdge],
    row_index: int,
) -> tuple[tuple[OtherHEdge, ...], tuple[str, ...]]:
    """Run every proposed edge through the INV-03 gates.

    Returns the surviving edges and one note per rejected edge.  A
    rejection never removes a person: the caller keeps ``persons`` verbatim,
    which is INV-03's "a failed check rejects the edge, never the person".
    """
    kept: list[OtherHEdge] = []
    notes: list[str] = []
    for offset, edge in enumerate(edges):
        index = row_index * 10 + offset
        if edge.kind == "parent-child":
            reason = _gate_parent_child(edge, index)
        elif edge.kind == "marriage":
            reason = _gate_marriage(edge, index)
        else:  # pragma: no cover - the parsers only build the two kinds
            reason = f"otherh-unknown-edge-kind: {edge.kind}"
        if reason is None:
            kept.append(edge)
        else:
            notes.append(reason)
    return tuple(kept), tuple(notes)


# ---------------------------------------------------------------------------
# glueckbm: the six-band parent-and-couple index
# ---------------------------------------------------------------------------

#: The label a glueckbm marriage row's child band carries.  Kept as a literal
#: because the grammar that reads it lives in ``non_bessarabian``.
_GLUECKBM_MARRIAGE = "marriage"


def _glueckbm_grammar() -> tuple:
    """The glueckbm grammar's one home, lazily imported.

    ``non_bessarabian`` is the registry module and may import this module at
    module scope after S06's wiring, so a module-scope import would be a
    cycle.  The two names returned are pure (no registry state), so each call
    is the same code the production parser runs: ``ParsingRefusal`` for the
    reason hand-off and ``_parse_glueckbm_records`` for the rows.
    """
    from .non_bessarabian import ParsingRefusal, _parse_glueckbm_records

    return ParsingRefusal, _parse_glueckbm_records


def parse_glueckbm_records(text: str) -> tuple[OtherHRecord, ...]:
    """Read the glueckbm index into persons-and-edges records.

    The column grammar (six bands, the marriage sentinel, the section-rule
    refusals, the row-level skips) is **not re-implemented here**: it stays
    in :func:`non_bessarabian._parse_glueckbm_records`, which M055/S04 landed
    and docs section 71 measures.  This function reuses it and lifts each
    record into the persons-and-edges view:

    * a **birth row** states the child (with the row's DATE/PLACE as the
      child's birth) and both parents.  The child cell prints a given name
      only, so its surname is resolved by the row convention's one home
      (``non_bessarabian._glueckbm_child_name``) before it becomes a person.
      Two parent-child edges are proposed, one anchored on each parent;
    * a **marriage row** states the groom and the bride and the row's
      DATE/PLACE as the marriage's.  One marriage edge is proposed, anchored
      on the groom in the document's own order (the review projection sorts
      the endpoints, exactly as Sterbhagen does).

    Refusals propagate with the grammar's own reasons, so the refusal
    vocabulary is unchanged by this view.

    The gates run before the record is returned: a pair whose two cells
    resolve to one identity, or a chronological violation the row's own
    years make positive, drops the edge and records a note while
    keeping every person the row named.
    """
    ParsingRefusal, parse_records = _glueckbm_grammar()
    try:
        parsed_records = tuple(parse_records(text))
    except ParsingRefusal as exc:
        raise OtherHRefusal(exc.reason) from None

    from .non_bessarabian import _glueckbm_child_name

    records: list[OtherHRecord] = []
    for parsed in parsed_records:
        if parsed.kind == _GLUECKBM_MARRIAGE:
            if not parsed.name or not parsed.spouse:
                continue
            groom = OtherHPerson(name=parsed.name, role="groom", sex="M")
            bride = OtherHPerson(name=parsed.spouse, role="bride", sex="F")
            edge = OtherHEdge(
                kind="marriage",
                role="spouse",
                anchor=parsed.name,
                relative=parsed.spouse,
                anchor_sex="M",
                relative_sex="F",
                event_date=parsed.event_date,
                event_place=parsed.event_place,
            )
            persons = (groom, bride)
            edges, notes = _apply_gates(persons, (edge,), parsed.row_index)
            records.append(
                OtherHRecord(
                    row_index=parsed.row_index,
                    raw_line=parsed.raw_line,
                    kind="marriage",
                    persons=persons,
                    edges=edges,
                    notes=notes,
                )
            )
            continue

        child_name = _glueckbm_child_name(parsed.name or "", parsed.father or "")
        if child_name is None:
            # The grammar's own contract already skips these rows; this guard
            # keeps the invariant here too if the child-name rule ever moves.
            continue
        child = OtherHPerson(
            name=child_name,
            role="child",
            birth_date=parsed.birth_date,
            birth_place=parsed.birth_place,
        )
        father = (
            OtherHPerson(name=parsed.father, role="father", sex="M")
            if parsed.father
            else None
        )
        mother = (
            OtherHPerson(name=parsed.mother, role="mother", sex="F")
            if parsed.mother
            else None
        )
        persons = tuple(p for p in (father, mother, child) if p is not None)
        proposed: list[OtherHEdge] = []
        for parent in (father, mother):
            if parent is None:
                continue
            proposed.append(
                OtherHEdge(
                    kind="parent-child",
                    role=parent.role,
                    anchor=parent.name,
                    relative=child_name,
                    anchor_sex=parent.sex,
                    relative_birth_date=child.birth_date,
                    relative_birth_place=child.birth_place,
                )
            )
        edges, notes = _apply_gates(persons, proposed, parsed.row_index)
        records.append(
            OtherHRecord(
                row_index=parsed.row_index,
                raw_line=parsed.raw_line,
                kind="birth",
                persons=persons,
                edges=edges,
                notes=notes,
            )
        )
    return tuple(records)


# ---------------------------------------------------------------------------
# kobbess: the two-line husband/wife index
# ---------------------------------------------------------------------------


def _kobbess_header_roles(labels: Sequence[str]) -> dict[str, int] | None:
    """Map the two-line index's husband-header bands onto the cells it needs.

    The first band is the person's own name (its label is
    ``Husband Last, First``), then ``Born``, ``Birthplace``, ``Film
    Film/It``, ``Village`` and ``Remarks`` in the published files.  Labels
    are matched rather than positions for the same reason the other columnar
    parsers do: the hybrid splitter snaps header offsets onto data gutters,
    so two adjacent header words can arrive in one band (``Film Film/It``),
    and a label that straddles a real cut can arrive split.  ``born`` and
    ``birthplace`` are required; village, film and remarks are optional
    (they are read as provenance or not at all), and any other band is
    ignored and stays in the verbatim row.
    """
    roles: dict[str, int] = {}

    def claim(role: str, index: int) -> bool:
        if role in roles:
            return False
        roles[role] = index
        return True

    for index, label in enumerate(labels):
        low = label.lower()
        if index == 0:
            claim("name", index)
        elif "birthplace" in low or "birth place" in low or "place" in low:
            if not claim("birthplace", index):
                return None
        elif "born" in low or "birth" in low:
            if not claim("born", index):
                return None
        elif "film" in low:
            claim("film", index)
        elif "village" in low:
            claim("village", index)
        elif "remark" in low:
            claim("remarks", index)
    if not {"name", "born"} <= roles.keys():
        return None
    return roles


def _kobbess_cuts(
    header: str, rows: Sequence[str]
) -> tuple[list[int], list[str]] | None:
    """Column cuts and labels for the two-line index, or ``None``.

    The survey's hybrid splitter, applied to this layout's own row set.  It
    cannot be ``registers._column_cuts`` verbatim: that helper derives its
    gutters from ``_data_rows`` (``Surname, Given`` at column 0), and this
    table's wife lines are indented while kobbess1's husband cells are the
    ``?`` placeholder -- so its row predicate would find almost nothing.  The
    geometry is the same idea with the layout's real row definition (every
    non-blank husband or wife line), and the same
    ``registers._header_tokens`` / ``_boundaries`` / ``_cut`` primitives.

    A label that writes across the next band's start means the bands found
    are not the bands the file has, so the document refuses rather than
    parsing misaligned people (the M044/MEM582 lesson).
    """
    from .registers import (
        _MAX_SNAP,
        _MIN_HEADER_TOKENS,
        _boundaries,
        _header_tokens,
    )

    tokens = _header_tokens(header)
    if len(tokens) < _MIN_HEADER_TOKENS:
        return None
    if len(rows) < _MIN_KOBBESS_ROWS:
        return None

    safe = _boundaries(list(rows))
    cuts = sorted(
        {
            (nearest if abs(nearest - start) <= _MAX_SNAP else start)
            for start, _label in tokens
            for nearest in [min(safe, key=lambda b: (abs(b - start), b))]
        }
    )
    if len(cuts) != len(tokens):
        # Two header tokens snapped to one cut: labels and bands would
        # misalign, so refuse rather than read a row into wrong columns.
        return None
    labels = [label for _start, label in tokens]
    for start, label in tokens:
        following = min([c for c in cuts if c > start], default=len(header) + 1)
        if start + len(label) > following:
            return None
    return cuts, labels


def _kobbess_band(
    fields: Sequence[str], roles: dict[str, int], role: str
) -> str:
    """One row's cell for ``role``, or "" when the band is absent."""
    index = roles.get(role)
    if index is None or index >= len(fields):
        return ""
    return fields[index].strip()


def _kobbess_line_cells(
    line: str, cuts: Sequence[int], roles: dict[str, int]
) -> tuple[str, str, str]:
    """A husband or wife line's (name, born, birthplace) cells, verbatim."""
    from .registers import _cut

    fields = _cut(line, list(cuts))
    return (
        _kobbess_band(fields, roles, "name"),
        _kobbess_band(fields, roles, "born"),
        _kobbess_band(fields, roles, "birthplace"),
    )


def _cell_birth_date(cell: str | None) -> str | None:
    """A ``Born`` cell verbatim when it states a year, else ``None``.

    The published index writes a bare year (``1855``), an uncertain one
    (``1888?``) or the unreadable-page placeholder.  A cell that states no
    year is an absence, not a date: ``None`` keeps "not read" distinct from a
    value the source printed.
    """
    date = _clean_cell(cell)
    if not date or not _stated_year(date):
        return None
    return date


def _kobbess_person(
    name: str, role: str, born: str, birthplace: str
) -> OtherHPerson | None:
    """One line as a person, or ``None`` when the line names nobody."""
    usable = _name_from_cell(name)
    if usable is None:
        return None
    return OtherHPerson(
        name=usable,
        role=role,
        birth_date=_cell_birth_date(born),
        birth_place=_cell_birth_place(birthplace),
        sex="M" if role == "husband" else "F",
    )


def parse_kobbess_records(text: str) -> tuple[OtherHRecord, ...]:
    """Read the two-line husband/wife index into persons-and-edges records.

    Each record is a husband line at column 0 followed by an indented wife
    line, both cut with the husband header's fixed-width bands.  The record
    states what the two lines say:

    * both lines name a person -> ``kind="marriage"``, two persons, one
      marriage edge (direction-free role ``"spouse"``; the source states no
      marriage date, so ``event_date``/``event_place`` stay ``None``);
    * one line names a person and the other is the ``?`` placeholder -> a
      ``kind="person"`` record holding that one person and no edge.  This is
      the kobbess1 shape (the file's husband column is the unreadable-page
      placeholder for most rows) and it is INV-03's own shape: the record's
      claim about a relationship cannot be stated, but the person it does
      name survives;
    * neither line names a person -> nothing to record; the pair is counted
      and skipped (the row-level-skip contract every parser here follows).

    Fail closed on the document, skip only the record.  A repeated husband
    or wife header line, or a standalone dashed section rule, refuses as
    ``kobbess-sections-unreliable`` -- the document states a second row
    grammar whose boundary this parser cannot establish.  A header whose
    bands do not line up, or a table with no readable record at all, refuses
    as ``kobbess-columns-unreliable``.

    ``row_index`` is the husband line's zero-based index inside the table
    body, so it is stable across re-parses; ``raw_line`` is the two-line
    block, which is the record's honest evidence granularity.
    """
    detection = detect_otherh_layout(text)
    if detection.layout is not OtherHLayout.KOBBESS:
        raise OtherHRefusal(REFUSAL_OTHERH_LAYOUT)
    header_index = detection.header_line_index
    wife_header_index = detection.secondary_header_line_index
    if header_index is None or wife_header_index is None:
        raise OtherHRefusal(REFUSAL_OTHERH_LAYOUT)

    lines = text.splitlines()
    husband_header = lines[header_index]
    wife_header = lines[wife_header_index]
    body = lines[wife_header_index + 1:]

    normalised_husband = " ".join(husband_header.split())
    normalised_wife = " ".join(wife_header.split())
    for raw in body:
        stripped = raw.strip()
        if not stripped:
            continue
        if _kobbess_is_section_rule(stripped):
            raise OtherHRefusal(REFUSAL_KOBBESS_SECTIONS)
        if " ".join(stripped.split()) in (normalised_husband, normalised_wife):
            raise OtherHRefusal(REFUSAL_KOBBESS_SECTIONS)

    record_lines = [raw for raw in body if raw.strip()]
    established = _kobbess_cuts(husband_header, record_lines)
    if established is None:
        raise OtherHRefusal(REFUSAL_KOBBESS_COLUMNS)
    cuts, labels = established
    roles = _kobbess_header_roles(labels)
    if roles is None:
        raise OtherHRefusal(REFUSAL_KOBBESS_COLUMNS)

    records: list[OtherHRecord] = []
    skipped = 0
    orphan_wives = 0
    #: The husband line being assembled: (body index, verbatim line, person).
    pending: tuple[int, str, OtherHPerson | None] | None = None

    def emit(
        husband: tuple[int, str, OtherHPerson | None] | None,
        wife: OtherHPerson | None,
        wife_line: str | None,
    ) -> None:
        """Append one finished record (or count it when it names nobody)."""
        nonlocal skipped
        if husband is None:
            return
        row_index, husband_line, husband_person = husband
        if husband_person is None and wife is None:
            skipped += 1
            return
        persons = tuple(p for p in (husband_person, wife) if p is not None)
        raw = husband_line if wife_line is None else f"{husband_line}\n{wife_line}"
        if husband_person is None or wife is None:
            records.append(
                OtherHRecord(
                    row_index=row_index,
                    raw_line=raw,
                    kind="person",
                    persons=persons,
                )
            )
            return
        edge = OtherHEdge(
            kind="marriage",
            role="spouse",
            anchor=husband_person.name,
            relative=wife.name,
            anchor_birth_date=husband_person.birth_date,
            anchor_birth_place=husband_person.birth_place,
            relative_birth_date=wife.birth_date,
            relative_birth_place=wife.birth_place,
            anchor_sex=husband_person.sex,
            relative_sex=wife.sex,
        )
        edges, notes = _apply_gates(persons, (edge,), row_index)
        records.append(
            OtherHRecord(
                row_index=row_index,
                raw_line=raw,
                kind="marriage",
                persons=persons,
                edges=edges,
                notes=notes,
            )
        )

    for offset, raw in enumerate(body):
        if not raw.strip():
            continue
        if raw[0].isspace():
            wife = _kobbess_line_person(raw, cuts, roles, "wife")
            if pending is None:
                # A wife line with no husband line above it: the marriage
                # cannot be stated, but the person the line names can.
                orphan_wives += 1
                if wife is not None:
                    records.append(
                        OtherHRecord(
                            row_index=offset,
                            raw_line=raw.rstrip(),
                            kind="person",
                            persons=(wife,),
                        )
                    )
                continue
            emit(pending, wife, raw.rstrip())
            pending = None
            continue
        if pending is not None:
            # A husband line with no wife line under it: its person survives,
            # the marriage it could not state does not (INV-03's shape).
            emit(pending, None, None)
        pending = (
            offset,
            raw.rstrip(),
            _kobbess_line_person(raw, cuts, roles, "husband"),
        )
    emit(pending, None, None)

    if not records:
        # Detection claimed the layout, yet no record states a readable
        # person: the columns were not established in practice (the same
        # all-or-nothing floor SPOUSE sets when every spouse cell is blank).
        raise OtherHRefusal(REFUSAL_KOBBESS_COLUMNS)

    if skipped or orphan_wives:
        # Row-level observability, never a name: the counts say how much of
        # the document was not readable; the verbatim text stays in the
        # source for a human.
        logger.debug(
            "kobbess: %d record(s) named nobody and %d wife line(s) had no "
            "husband line; %d record(s) kept",
            skipped,
            orphan_wives,
            len(records),
        )
    return tuple(records)


def _kobbess_line_person(
    line: str, cuts: Sequence[int], roles: dict[str, int], role: str
) -> OtherHPerson | None:
    """One husband or wife line as a person (``None`` when it names nobody)."""
    name, born, birthplace = _kobbess_line_cells(line, cuts, roles)
    return _kobbess_person(name, role, born, birthplace)


def _kobbess_is_section_rule(stripped: str) -> bool:
    """A standalone dashed line that opens or closes a section."""
    return bool(re.match(r"^-{2,}\s*\S", stripped))


# ---------------------------------------------------------------------------
# Document-level parsing
# ---------------------------------------------------------------------------


def parse_otherh_document(text: str | None, url: str = "") -> OtherHDocument:
    """Detect and parse one OTHERH document into persons and edges.

    ``url`` is provenance only; it never selects a layout.  Every failure
    path returns an empty record set with a named refusal:

    * detection's own reasons (``empty-document``, ``ambiguous-header``,
      ``conflicting-headers``, ``otherh-layout-unreadable``);
    * the layout parser's reasons (see the module docstring).

    A layout parser that raises anything else is a broken parser, and a
    ``parser-error`` refusal keeps a half-emitted record set from ever being
    trusted -- the same fail-closed contract ``non_bessarabian.parse_document``
    applies to the formats registered there.
    """
    detection = detect_otherh_layout(text)
    if detection.layout is None:
        return OtherHDocument(
            layout=None,
            records=(),
            refusal_reason=detection.reason or REFUSAL_OTHERH_LAYOUT,
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    parser = (
        parse_glueckbm_records
        if detection.layout is OtherHLayout.GLUECKBM
        else parse_kobbess_records
    )
    try:
        records = tuple(parser(text or ""))
    except OtherHRefusal as exc:
        logger.debug(
            "otherh parser refused: layout=%s url=%s reason=%s",
            detection.layout.value,
            url,
            exc.reason,
        )
        return OtherHDocument(
            layout=detection.layout,
            records=(),
            refusal_reason=exc.reason,
            header_line_index=detection.header_line_index,
            document_url=url,
        )
    except Exception as exc:  # fail closed: a broken parser is a refusal
        logger.warning(
            "otherh parser failed: layout=%s url=%s error=%s",
            detection.layout.value,
            url,
            type(exc).__name__,
        )
        return OtherHDocument(
            layout=detection.layout,
            records=(),
            refusal_reason="parser-error",
            header_line_index=detection.header_line_index,
            document_url=url,
        )

    return OtherHDocument(
        layout=detection.layout,
        records=records,
        refusal_reason=None,
        header_line_index=detection.header_line_index,
        document_url=url,
    )


def records_as_parsed(document: OtherHDocument):
    """The document's records in the format-neutral ``ParsedRecord`` shape.

    The registry's seam consumes ``non_bessarabian.ParsedRecord`` rows; this
    adapter lets S06 hand these layouts to it without a second row model.
    It is a **records-only** conversion: the candidate projection for these
    layouts is :func:`project_otherh_document`, whose per-layout rules (a
    kobbess line is about its person; a glueckbm row is about a relationship)
    are not expressible in the generic ``ParsedRecord`` projection -- S06 must
    dispatch the projection per layout rather than route these records
    through the glueckbm-only branch in ``_project_records``.
    """
    from .non_bessarabian import ParsedRecord

    records: list[ParsedRecord] = []
    for record in document.records:
        if record.kind == "marriage" and len(record.persons) >= 2:
            anchor, relative = record.persons[0], record.persons[1]
            edge = record.edges[0] if record.edges else None
            records.append(
                ParsedRecord(
                    row_index=record.row_index,
                    raw_line=record.raw_line,
                    role="spouse",
                    kind="marriage",
                    name=anchor.name,
                    spouse=relative.name,
                    event_date=edge.event_date if edge else None,
                    event_place=edge.event_place if edge else None,
                )
            )
        elif record.kind == "birth":
            child = next((p for p in record.persons if p.role == "child"), None)
            father = next((p for p in record.persons if p.role == "father"), None)
            mother = next((p for p in record.persons if p.role == "mother"), None)
            if child is None:
                continue
            records.append(
                ParsedRecord(
                    row_index=record.row_index,
                    raw_line=record.raw_line,
                    role="child",
                    kind="birth",
                    name=child.name,
                    father=father.name if father else None,
                    mother=mother.name if mother else None,
                    birth_date=child.birth_date,
                    birth_place=child.birth_place,
                )
            )
        else:
            person = record.persons[0] if record.persons else None
            if person is None:
                continue
            records.append(
                ParsedRecord(
                    row_index=record.row_index,
                    raw_line=record.raw_line,
                    role="person",
                    kind="person",
                    name=person.name,
                    sex=person.sex,
                    birth_date=person.birth_date,
                    birth_place=person.birth_place,
                )
            )
    return tuple(records)


# ---------------------------------------------------------------------------
# Subject-relative projection: persons into facts, edges into review candidates
# ---------------------------------------------------------------------------

#: The layout whose row is *about its person*: a kobbess husband/wife line
#: states that person's own birth data under their own name cell, so its
#: vitals are a person fact for the subject.  A glueckbm row is about a
#: relationship and keeps its birth data on the candidate (docs section 71),
#: so it is deliberately absent from this set.
PERSON_FACT_LAYOUTS = frozenset({OtherHLayout.KOBBESS})


@dataclass(frozen=True)
class OtherHResult:
    """The subject-relative projection of one parsed document.

    ``person_facts`` are facts about the crawl subject (INV-01: a record that
    names somebody else is that person's statement, and their own visit Siedkamp
    read it).  ``candidates`` are the relationship claims the document makes
    about the subject, behind the review gate.  ``layout``/``refusal_reason``
    are the per-document observability record.
    """

    person_facts: tuple = ()
    candidates: tuple[CandidateFact, ...] = ()
    layout: OtherHLayout | None = None
    refusal_reason: str | None = None
    record_count: int = 0


def project_otherh_document(
    document: OtherHDocument,
    subject_given: str,
    subject_surname: str,
) -> OtherHResult:
    """Project a parsed OTHERH document into subject-relative facts/edges.

    INV-01 is exact: only a record that names the crawl subject emits
    anything, and only the claim that includes them.  A kobbess record read
    for the husband yields his person fact and the couple's marriage claim,
    never the wife's birth data as a fact (her own visit reads the same
    document and gets it).

    * A **person fact** is emitted only for a layout whose row is about its
      person (:data:`PERSON_FACT_LAYOUTS`) and only for the subject's own
      name cell: the row states their birth year/place and the column-stated
      sex.  Evidence is the verbatim line, keyed per field, exactly as the
      other non-Bessarabian parsers cite it.
    * A **parent-child candidate** is anchored on the parent (the glueckbm
      shape, docs section 71): ``role`` is the parent cell's own label and
      ``relative_name`` is the child, with the child's stated birth data.  A
      pair whose two endpoints resolve to one identity states no
      relationship and is skipped rather than queued.
    * A **marriage candidate** is direction-free: the two endpoints are
      stored sorted (case-insensitive, verbatim), ``role="spouse"``, each
      side's stated birth data kept beside its name, and any stated marriage
      year/place in the ``marriage_*`` fields.

    Candidates are deduplicated by :func:`candidate_stable_id`, so a document
    that prints one couple twice (the two-line index does) still yields one
    reviewable claim -- and the same claim from either spouse's viewpoint
    yields one id (D201).
    """
    result = OtherHResult(
        layout=document.layout,
        refusal_reason=document.refusal_reason,
        record_count=len(document.records),
    )
    if not document.records:
        return result

    want = _identity(subject_given, subject_surname)
    from .extraction import PersonFact

    seen_person: set[tuple] = set()
    seen_candidate: set[str] = set()
    person_facts: list = []
    candidates: list[CandidateFact] = []
    emit_person_facts = document.layout in PERSON_FACT_LAYOUTS

    def keep(candidate: CandidateFact) -> None:
        candidate_id = candidate_stable_id(candidate)
        if candidate_id in seen_candidate:
            return
        seen_candidate.add(candidate_id)
        candidates.append(candidate)

    for record in document.records:
        subject_person = next(
            (
                person
                for person in record.persons
                if _identity_of(person.name) == want
            ),
            None,
        )
        record_names_subject = subject_person is not None

        if emit_person_facts and record_names_subject and subject_person is not None:
            # Keyed on what the fact actually states (the year, not the raw
            # cell), so two cells spelling the same year -- "1888" and
            # "1888?" -- are one claim about one person.
            birth_year = _stated_year(subject_person.birth_date)
            fact_key = (
                subject_person.name,
                birth_year,
                subject_person.birth_place,
                subject_person.sex,
            )
            if fact_key not in seen_person:
                seen_person.add(fact_key)
                evidence = {
                    field: record.raw_line
                    for field, value in (
                        ("birth_year", birth_year),
                        ("birth_place", subject_person.birth_place),
                        ("sex", subject_person.sex),
                    )
                    if value
                }
                person_facts.append(
                    PersonFact(
                        raw_name=subject_person.name,
                        birth_year=birth_year,
                        birth_place=subject_person.birth_place,
                        sex=subject_person.sex,
                        is_subject=True,
                        document_url=document.document_url,
                        evidence=evidence,
                    )
                )

        if not record_names_subject:
            continue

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
                        format=OTHERH_FORMAT,
                        kind="parent-child",
                        role=edge.role,
                        subject_name=edge.anchor,
                        relative_name=edge.relative,
                        document_url=document.document_url,
                        row_index=record.row_index,
                        evidence_snippet=record.raw_line,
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
                birth_data = {
                    edge.anchor: (
                        _year_int(edge.anchor_birth_date),
                        edge.anchor_birth_place,
                    ),
                    edge.relative: (
                        _year_int(edge.relative_birth_date),
                        edge.relative_birth_place,
                    ),
                }
                subject_name, relative_name = sorted(
                    (edge.anchor, edge.relative),
                    key=lambda name: (name.casefold(), name),
                )
                subject_birth, relative_birth = birth_data[subject_name], (
                    birth_data[relative_name]
                )
                keep(
                    CandidateFact(
                        format=OTHERH_FORMAT,
                        kind="marriage",
                        role="spouse",
                        subject_name=subject_name,
                        relative_name=relative_name,
                        document_url=document.document_url,
                        row_index=record.row_index,
                        evidence_snippet=record.raw_line,
                        subject_birth_year=subject_birth[0],
                        subject_birth_place=subject_birth[1],
                        relative_birth_year=relative_birth[0],
                        relative_birth_place=relative_birth[1],
                        marriage_year=_year_int(edge.event_date),
                        marriage_place=edge.event_place,
                    )
                )

    result = OtherHResult(
        person_facts=tuple(person_facts),
        candidates=tuple(candidates),
        layout=document.layout,
        refusal_reason=document.refusal_reason,
        record_count=len(document.records),
    )
    return result


def _year_int(date: str | None) -> int | None:
    """A stated date's four-digit year as a candidate's ``int``, or ``None``."""
    year = _stated_year(date)
    return int(year) if year else None


_variant_table_cache = None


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


# ---------------------------------------------------------------------------
# Named-person census helper
# ---------------------------------------------------------------------------


def record_person_names(record: OtherHRecord) -> tuple[str, ...]:
    """Every identity-usable name one record states, in the document's order.

    The one home for "which cells of an OTHERH row name a person", so a
    consumer that groups a document by its own name cells (the yield census)
    cannot drift from the projection.  A glueckbm record's persons already
    carry the child's resolved surname, so no second resolution happens here.
    """
    return tuple(person.name for person in record.persons if person.name)


__all__ = [
    "OtherHDocument",
    "OtherHDetection",
    "OtherHEdge",
    "OtherHLayout",
    "OtherHPerson",
    "OtherHRecord",
    "OtherHRefusal",
    "OtherHResult",
    "OTHERH_FORMAT",
    "PARSER_VERSION",
    "PERSON_FACT_LAYOUTS",
    "REFUSAL_GLUECKBM_COLUMNS",
    "REFUSAL_GLUECKBM_SECTIONS",
    "REFUSAL_AMBIGUOUS_HEADER",
    "REFUSAL_CONFLICTING_HEADERS",
    "REFUSAL_KOBBESS_COLUMNS",
    "REFUSAL_KOBBESS_SECTIONS",
    "REFUSAL_OTHERH_LAYOUT",
    "detect_otherh_layout",
    "is_otherh_document",
    "parse_glueckbm_records",
    "parse_kobbess_records",
    "parse_otherh_document",
    "project_otherh_document",
    "record_person_names",
    "records_as_parsed",
]
