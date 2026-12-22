"""Hand-rolled GEDCOM 5.5.1 writer.

No maintained, reliable *writer* library exists for GEDCOM (the common
Python packages are read-oriented), so this writes directly against the
spec. Kept deliberately simple: only the tags this tool actually has data
for.

Confidence gating: a relationship is only turned into a structural
HUSB/WIFE/CHIL link if its confidence is >= ``min_confidence_for_structural_fam``.
Everything else (low-confidence candidates, and sibling relationships,
which GEDCOM has no standalone tag for) is recorded as a NOTE on the
individuals involved instead -- visible for manual review in Gramps, but
never silently asserted as fact.

Emigration: each distinct destination a person's documents state becomes
one ``EMIG`` event (M062/S03) -- ``TYPE`` carries the destination (GEDCOM
5.5.1 has no dedicated destination tag), ``PLAC`` the place the row itself
recorded when it states one, ``NOTE`` the verbatim row, and one ``SOUR``
per stating document.  A person with no emigration statement emits no
EMIG block, so their record stays byte-identical.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path

from .graph import PersonGraph
from .kinship import (
    CONNECTION_DISCONNECTED,
    Kinship,
    connection_category,
    kinship_dot_member_ids,
    kinship_of,
)
from .models import FactStatement, Person, Relationship
from .normalization import is_placeholder_name_cell
from .place_enrichment import enrichment_for
from .war_death import UNSTATED_WAR

# Child of the application logger the CLI configures (``odessa`` in
# ``logging_setup``), so the per-file EMIG count is visible in a real run's
# console/file handler as well as under caplog.  A module-scoped
# ``__name__`` logger (``odessa_tool.gedcom_export``) would propagate to
# the unconfigured root and silently drop the INFO line.
_log = logging.getLogger("odessa.gedcom_export")

_MAX_LINE_VALUE_LEN = 200

#: GEDCOM 5.5.1 event tag for a stated emigration (M062/S03).
_EMIG_TAG = "EMIG"

_MONTH_ABBREVS = {
    "jan": "JAN", "feb": "FEB", "mar": "MAR", "apr": "APR", "may": "MAY", "jun": "JUN",
    "jul": "JUL", "aug": "AUG", "sep": "SEP", "sept": "SEP", "oct": "OCT", "nov": "NOV", "dec": "DEC",
}
_DATE_FIELD_RE = re.compile(r"^(?:(?P<day>\d{1,2})\s+)?(?:(?P<month>[A-Za-z]+)\.?\s+)?(?P<year>\d{3,4})$")
_RANGE_DATE_RE = re.compile(r"^(\d{3,4})\s*-\s*(\d{3,4})$")
_YEAR_ONLY_RE = re.compile(r"^\d{3,4}$")


def _escape(text: str) -> str:
    return text.replace("@", "@@")


def _format_gedcom_date(raw: str) -> str:
    """Normalize a source-text date (e.g. "20 Oct 1902", "Jul 1929",
    "1855") into GEDCOM 5.5.1's DATE grammar, which requires an
    uppercase 3-letter month code (``OCT``, not ``Oct``/``October``).
    Gramps' importer enforces this strictly and silently drops/blanks a
    date it can't parse -- unlike lenient GEDCOM libraries -- so this
    normalization is required, not cosmetic. Anything that doesn't fit
    the grammar is wrapped as a GEDCOM date phrase, "(<text>)", so it's
    at least preserved as visible text rather than dropped."""
    raw = raw.strip()
    m = _DATE_FIELD_RE.match(raw)
    if not m:
        return f"({_escape(raw)})"
    day, month, year = m.group("day"), m.group("month"), m.group("year")
    month_code = None
    if month:
        month_token = month.rstrip(".").lower()
        month_code = _MONTH_ABBREVS.get(month_token) or _MONTH_ABBREVS.get(month_token[:3])
    if month and not month_code:
        return f"({_escape(raw)})"
    if month_code and day:
        return f"{day} {month_code} {year}"
    if month_code:
        return f"{month_code} {year}"
    return year


def _format_death_context_date(year_text: str) -> str:
    """Map a ``DeathContext.year`` string to a GEDCOM approximate/range
    date.

    A war-death remark states the war rather than a dated ``d.`` event,
    so a single year is approximate (``ABT 1918``) and a span is a range
    (``BET 1914 AND 1918``).  ``war_death.py`` already normalizes a range
    to an ASCII hyphen, so the en/em-dash forms never arrive here; any
    year text that is neither a bare year nor a range falls back to the
    generic date normalizer rather than fabricating a qualifier."""
    year_text = year_text.strip()
    match = _RANGE_DATE_RE.match(year_text)
    if match:
        return f"BET {match.group(1)} AND {match.group(2)}"
    if _YEAR_ONLY_RE.match(year_text):
        return f"ABT {year_text}"
    return _format_gedcom_date(year_text)


def _add_text(lines: list[str], level: int, tag: str, text: str) -> None:
    """Append a (possibly long, possibly multi-line) value using
    GEDCOM CONT (newline) / CONC (continuation) records."""
    text = _escape(text)
    first_line = True
    for line_idx, raw_line in enumerate(text.split("\n")):
        chunks = [raw_line[i : i + _MAX_LINE_VALUE_LEN] for i in range(0, len(raw_line), _MAX_LINE_VALUE_LEN)] or [""]
        for chunk_idx, chunk in enumerate(chunks):
            if first_line:
                lines.append(f"{level} {tag} {chunk}")
                first_line = False
            elif chunk_idx == 0:
                lines.append(f"{level + 1} CONT {chunk}")
            else:
                lines.append(f"{level + 1} CONC {chunk}")


def _emit_place_enrichment(
    lines: list[str], level: int, place: str, enrich: bool,
) -> None:
    """Append GEDCOM 5.5.1 place-enrichment structure below a PLAC line.

    ``level`` is the PLAC line's own level, so MAP lands at ``level + 1``
    and LATI/LONG at ``level + 2``.  The PLAC value itself is the historic
    name (as recorded at the time of the event); the enrichment adds the
    coordinates and the current name, both from the curated dataset.  The
    current name has no standard GEDCOM tag, so it is a NOTE -- the
    conformant fallback -- with a clear ``current name:`` prefix.

    ``enrich`` false (``--no-place-enrichment``) skips the lookup entirely,
    keeping the PLAC line byte-identical to the pre-enrichment writer.
    """
    if not enrich:
        return
    enrichment = enrichment_for(place)
    if enrichment is None:
        return
    lat = enrichment.latitude()
    long = enrichment.longitude()
    if lat is not None and long is not None:
        lines.append(f"{level + 1} MAP")
        lines.append(f"{level + 2} LATI {lat}")
        lines.append(f"{level + 2} LONG {long}")
    if enrichment.current_name:
        _add_text(
            lines, level + 1, "NOTE",
            f"current name: {enrichment.current_name}",
        )


def _emigration_destination_groups(
    person: Person,
) -> list[tuple[str, list[FactStatement]]]:
    """Group the person's emigration claims by destination (M062/S03).

    One GEDCOM EMIG event is one *claim*: the same destination stated by
    two documents is one event that cites both documents (the multi-SOUR
    shape M065/S03 established for facts), while two documents stating
    different destinations stay two events -- a person either went to one
    place or the documents disagree, and collapsing the disagreement into
    one event would hide it exactly as the single-winner citation used to.

    Groups keep arrival order (D193): the order the destinations first
    appear in ``person.statements_for``.  A statement with an empty
    destination text cannot be rendered as ``Emigration to`` and is
    skipped; the crawl's merge policy never stores one, so that guard is
    only for a hand-built store.
    """
    groups: dict[str, list[FactStatement]] = {}
    order: list[str] = []
    for statement in person.statements_for("emigration_destination"):
        destination = statement.value_text()
        if not destination:
            continue
        if destination not in groups:
            groups[destination] = []
            order.append(destination)
        groups[destination].append(statement)
    return [(destination, groups[destination]) for destination in order]


def _emigration_recorded_place(
    person: Person, statements: list[FactStatement],
) -> str | None:
    """The place the emigration row itself recorded, if it stated one.

    A children row may state a genuine place beside the migration remark
    (``1855 Tarutino   to Canada``): extraction keeps both claims, and
    both cite the same verbatim row.  The row is the join key -- a
    ``birth_place`` statement that cites one of this group's rows, from
    the same document, is the place this EMIG event records.  Matching on
    the document URL alone would be too loose: another row of the same
    family sheet can state a different place for a different fact.

    The common ``to Canada`` cell states no place at all, so the event
    carries no PLAC line rather than a fabricated one.

    A birth place is the departure place a GEDCOM EMIG event names --
    the destination is already the event's TYPE -- so the place recorded
    on the row travels with the claim instead of being thrown away.
    """
    rows: set[str] = set()
    urls: set[str] = set()
    for statement in statements:
        if statement.document_url:
            urls.add(statement.document_url)
        for source in statement.evidence:
            if source.evidence_text:
                rows.add(source.evidence_text)
    if not rows:
        return None
    for birth in person.statements_for("birth_place"):
        if birth.document_url not in urls:
            continue
        if any(
            source.evidence_text in rows
            for source in birth.evidence
            if source.evidence_text
        ):
            return birth.value_text() or None
    return None


def _emigration_year_for(
    person: Person, statements: list[FactStatement],
) -> str | None:
    """The year a dated emigration fragment states, if it stated one.

    A children row can state both the year and the destination
    (``m. <name>, 1910 to Halliday, South Dakota``): extraction keeps both
    claims and both cite the same verbatim row.  The row is the join key --
    an ``emigration_year`` statement that cites one of this group's rows is
    the year this EMIG event records.  The whole-cell "to Canada" shape
    states no year, so the event carries no DATE line rather than a
    fabricated one.
    """
    rows: set[str] = set()
    urls: set[str] = set()
    for statement in statements:
        if statement.document_url:
            urls.add(statement.document_url)
        for source in statement.evidence:
            if source.evidence_text:
                rows.add(source.evidence_text)
    if not rows:
        return None
    for year in person.statements_for("emigration_year"):
        if year.document_url not in urls:
            continue
        if any(
            source.evidence_text in rows
            for source in year.evidence
            if source.evidence_text
        ):
            return year.value_text() or None
    return None


def _format_provenance(rel: Relationship, relation_phrase: str) -> str:
    """One relationship's evidence, headed by ``relation_phrase`` saying
    *who* it was with.

    Naming the other person is not decoration. The rest of the heading --
    type, confidence, pattern -- plus the source URL and the quoted
    snippet are all properties of the *document*, so every candidate the
    same pattern pulls off the same family sheet renders identically
    without it. A mother of four then carried the same anonymous sentence
    four times, with nothing to say which child each was about."""
    return (
        f"[{relation_phrase}, confidence {rel.confidence:.2f}, pattern "
        f"{rel.evidence.pattern_name}] source: {rel.evidence.document_url} "
        f"-- \"{rel.evidence.snippet_text}\""
    )


def _sex_provenance_note_lines(person: Person) -> list[str]:
    """The SEX fact's provenance as NOTE prose, one line per evidence row.

    GEDCOM 5.5.1 defines ``INDIVIDUAL_SEX`` as ``n SEX <SEX_VALUE>`` with
    no subordinate structures, so a ``2 SOUR`` citation under ``SEX`` is
    invalid GEDCOM -- not merely unusual. Gramps enforces that: its
    ``__person_sex`` reads only the value and the citation reaches
    ``__ignore``, which reports "Tag recognized but not supported" and
    skips ``PAGE``/``DATA``/``TEXT`` with "Skipped subordinate line".

    The same ``(value, document_url, evidence_text)`` triples the
    citation path would carry are emitted here as visible NOTE lines
    instead, so the document and matched row stay readable in Gramps
    without an illegal structure. Dedup matches the citation writers:
    one line per distinct triple, in statement arrival order. A statement
    with a document but no evidence rows keeps an empty quoted gap
    (D230's visible-absence rule) rather than dropping the citation.
    """
    note_lines: list[str] = []
    seen: list[tuple[str, str, str]] = []
    # The exported 1 SEX line follows the winning statement. When that
    # winner carries no linked source (the provenance-less scalar path --
    # the sex property setter, which identity surgery uses to copy a
    # derived scalar), a linked statement of a DIFFERENT value would
    # contradict the exported line, so only same-value citations are kept;
    # the gap note below then flags the missing source for the value that
    # actually survives.
    winner = person.winner_statement("sex")
    winner_value = winner.value_text() if winner is not None else None
    winner_source_less = (
        winner is not None and not winner.document_url and bool(winner_value)
    )
    for statement in person.statements_for("sex"):
        url = statement.document_url
        if not url:
            continue
        value = statement.value_text()
        if winner_source_less and value != winner_value:
            continue
        evidence_texts = [
            source.evidence_text for source in statement.evidence
        ] or [""]
        for evidence_text in evidence_texts:
            triple = (value, url, evidence_text)
            if triple in seen:
                continue
            seen.append(triple)
            note_lines.append(
                f'Sex stated as {value}. Source: {url} -- "{evidence_text}"'
            )
    if winner_source_less:
        # The exported 1 SEX has no linked source to cite. Say so, the way
        # every honest-gap writer in this exporter does: keep the fact,
        # never fabricate a citation, point the reviewer at the gap.
        note_lines.append(
            "Sex recorded without a linked source row -- verify against the source documents."
        )
    return note_lines


def _pair_phrase(graph: PersonGraph, rel: Relationship) -> str:
    """How a relationship reads with neither participant privileged --
    for a FAM note, which belongs to the family rather than to a person."""
    person_a = graph.get_person(rel.person_a).display_name()
    person_b = graph.get_person(rel.person_b).display_name()
    if rel.type == "parent-child":
        return f"parent-child, {person_a} is the parent of {person_b}"
    return f"{rel.type}, {person_a} and {person_b}"


def _side_phrase(graph: PersonGraph, rel: Relationship, from_person_id: str) -> str:
    """How a relationship reads from one participant's side, naming the
    other -- for a note attached to that participant's INDI record."""
    other_id = rel.person_b if rel.person_a == from_person_id else rel.person_a
    other = graph.get_person(other_id).display_name()
    if rel.type == "parent-child":
        role = "parent of" if rel.person_a == from_person_id else "child of"
    else:
        role = f"{rel.type} of"
    return f"{rel.type}, this person is the {role} {other}"


def _kinship_annotation(
    graph: PersonGraph,
    root_id: str,
    person_id: str,
    kinship: Kinship,
) -> tuple[list[str], str]:
    """The custom tags plus the one human-readable NOTE for one INDI.

    Four classes, matching the kinship census one-to-one:

    * ``blood`` -- a real MRCA path (the origin is degree 0 / ``self``), so
      it also carries the degree, removal and kinship term;
    * ``affinal`` -- a spouse of a blood relative, no blood path of its own;
    * ``unrelated`` -- connected to the origin, but only through siblings,
      marriages or an in-law step: :func:`kinship.connection_category`
      names which;
    * ``disconnected`` -- no relationship edge ties the person to the
      origin at all, so there is no connection category to name.

    Values are ASCII tag names/values (GEDCOM custom tags are
    ``_``-prefixed) and go through :func:`_escape` like every other value.
    The NOTE wording is deliberately the same vocabulary the kinship CSV
    uses, so a reviewer reading the file in Gramps sees ``first cousin
    (degree 4, removal 0)`` rather than a tag name.
    """
    if kinship.degree is not None:
        degree = kinship.degree
        removal = kinship.removal if kinship.removal is not None else 0
        return (
            [
                "1 _KINSHIP blood",
                "1 _AFFINAL N",
                "1 _CONNECTION blood",
                f"1 _DEGREE {degree}",
                f"1 _REMOVAL {removal}",
                f"1 _KINSHIP_TYPE {_escape(kinship.term)}",
            ],
            f"Kinship: {kinship.term} (degree {degree}, removal {removal})",
        )
    if kinship.affinal:
        return (
            [
                "1 _KINSHIP affinal",
                "1 _AFFINAL Y",
                "1 _CONNECTION affinal",
            ],
            "Kinship: affinal",
        )
    category = connection_category(graph, root_id, person_id)
    if category is None or category == CONNECTION_DISCONNECTED:
        return (
            [
                "1 _KINSHIP disconnected",
                "1 _AFFINAL N",
                "1 _CONNECTION disconnected",
            ],
            "Connection: disconnected",
        )
    return (
        [
            "1 _KINSHIP unrelated",
            "1 _AFFINAL N",
            f"1 _CONNECTION {_escape(category)}",
        ],
        f"Connection: {category}",
    )


def write_gedcom(
    graph: PersonGraph,
    path: Path,
    min_confidence_for_structural_fam: float = 0.5,
    submitter_name: str = "odessa_tool",
    only_person_ids: set[str] | None = None,
    root_id: str | None = None,
    tool_sha: str | None = None,
    enrich_places: bool = True,
) -> None:
    """Write ``graph`` to a GEDCOM file at ``path``.

    ``root_id``, when given, is the census origin: every INDI then carries
    ``_KINSHIP``/``_AFFINAL``/``_CONNECTION`` (plus degree/removal/term for
    blood) and one human-readable NOTE line naming the same relationship.
    The classification is computed once for the whole file (see
    :func:`kinship.kinship_of`, and :func:`kinship.connection_category` for
    the non-kin half). With ``root_id=None`` no kinship tag or note is
    emitted.

    Every INDI record carries two identity tags: ``_STID`` (the
    content-derived stable id, which may repeat for same-named people with
    no disambiguating birth/death data) and ``_SID`` (the unique within-file
    ``P<n>`` record handle).

    ``only_person_ids``, when given, restricts the export to that subset
    (e.g. ``graph.connected_people(root_id)``) -- used for the
    subject-relatives-only export, which drops same-named people whose
    documents never actually linked back to the crawl subject. A family
    is kept only when every member (husband/wife/children) is in the
    subset; by construction of connected_people this is equivalent to
    "any member is in the subset", since two people sharing a family
    edge are always in the same connected component together.

    ``tool_sha``, when given, is stamped as a ``1 NOTE`` line (``tool-sha
    <sha>``) in the header so an export can be traced to the exact code that
    produced it (see :func:`odessa_tool.version.tool_sha`). The note is a
    standard GEDCOM ``NOTE`` rather than a custom ``_``-prefixed tag, so
    Gramps imports it without a "Line ignored as not understood" warning.
    It is deterministic -- the same commit yields the same bytes -- so it
    never disturbs the byte-identical re-run invariant. ``None`` (the
    default) omits the stamp entirely, keeping the file byte-identical to a
    pre-stamp export.

    ``enrich_places`` (default True) appends GEDCOM 5.5.1 place-enrichment
    structure -- MAP/LATI/LONG coordinates and a ``current name:`` NOTE --
    below every PLAC value the curated ``place_enrichment.json`` dataset
    resolves. False restores the pre-enrichment writer byte-for-byte (the
    ``--no-place-enrichment`` CLI rollback).
    """
    kinship_map = kinship_of(graph, root_id) if root_id is not None else None

    people = sorted(graph.people(), key=lambda p: p.id)
    if only_person_ids is not None:
        people = [p for p in people if p.id in only_person_ids]
    families = graph.families(min_confidence=min_confidence_for_structural_fam)
    if only_person_ids is not None:
        families = [
            fam for fam in families
            if (fam.husb_id is None or fam.husb_id in only_person_ids)
            and (fam.wife_id is None or fam.wife_id in only_person_ids)
            and all(cid in only_person_ids for cid in fam.child_ids)
        ]

    # id remaps, in case Person/FamilyGroup ids ever aren't already GEDCOM-safe
    indi_xref = {p.id: f"@I{i + 1}@" for i, p in enumerate(people)}
    fam_xref = {fam.id: f"@F{i + 1}@" for i, fam in enumerate(families)}

    spouse_fam_of_pair: dict[frozenset[str], str] = {}
    parent_child_fam_of: dict[tuple[str, str], str] = {}
    famc_of_child: dict[str, list[str]] = {}
    fams_of_parent: dict[str, list[str]] = {}

    for fam in families:
        parents = [pid for pid in (fam.husb_id, fam.wife_id) if pid]
        if len(parents) == 2:
            spouse_fam_of_pair[frozenset(parents)] = fam.id
        for pid in parents:
            fams_of_parent.setdefault(pid, []).append(fam.id)
        for child_id in fam.child_ids:
            for pid in parents:
                parent_child_fam_of[(pid, child_id)] = fam.id
            famc_of_child.setdefault(child_id, []).append(fam.id)

    # Bucket every relationship into structural provenance notes (attached
    # to the FAM it was promoted into) or unverified/unstructurable notes
    # (attached directly to the individuals involved).
    fam_notes: dict[str, list[str]] = {fam.id: list(fam.notes) for fam in families}
    indi_extra_notes: dict[str, list[str]] = {}

    def note_on_indi(person_id: str, text: str) -> None:
        # Appended only once, matching how PersonGraph.merge_person_attrs
        # already treats Person.notes: two edges for one pair that differ
        # only in direction are one piece of evidence, not two.
        notes = indi_extra_notes.setdefault(person_id, [])
        if text not in notes:
            notes.append(text)

    for rel in graph.relationships():
        fam_id = None
        if rel.type == "spouse":
            fam_id = spouse_fam_of_pair.get(frozenset({rel.person_a, rel.person_b}))
        elif rel.type == "parent-child":
            fam_id = parent_child_fam_of.get((rel.person_a, rel.person_b))

        if fam_id is not None and rel.confidence >= min_confidence_for_structural_fam:
            note = _format_provenance(rel, _pair_phrase(graph, rel))
            if note not in fam_notes[fam_id]:
                fam_notes[fam_id].append(note)
        else:
            for person_id in (rel.person_a, rel.person_b):
                note_on_indi(person_id, (
                    "Unverified/unstructured relationship candidate: "
                    + _format_provenance(rel, _side_phrase(graph, rel, person_id))
                ))

    source_index: dict[str, int] = {}
    _next_snum = [1]

    def _register_source(url: str) -> int:
        if url not in source_index:
            source_index[url] = _next_snum[0]
            _next_snum[0] += 1
        return source_index[url]

    def _emit_citations(lines: list[str], level: int, fact_provenance: dict, fields: list[str]) -> None:
        seen: list[tuple[str, str]] = []
        for field in fields:
            fs = fact_provenance.get(field)
            if fs is None:
                continue
            pair = (fs.document_url, fs.evidence_text)
            if pair not in seen:
                seen.append(pair)
        for url, evidence_text in seen:
            snum = _register_source(url)
            lines.append(f"{level} SOUR @S{snum}@")
            lines.append(f"{level + 1} PAGE {_escape(url)}")
            lines.append(f"{level + 1} DATA")
            _add_text(lines, level + 2, "TEXT", evidence_text)

    def _emit_citations_for_statements(
        lines: list[str], level: int, statements: list[FactStatement],
    ) -> None:
        """Cite every document behind an explicit statement set (M065/S03).

        The shared body of the multi-SOUR path: one citation per distinct
        ``(document_url, evidence_text)`` pair, in arrival order.  The
        field-driven :func:`_emit_statement_citations` and the emigration
        emitter both call this, so there is exactly one citation
        mechanism in the writer.

        Three shapes, matching the store's own semantics:

        * a SOURCE-LESS statement (empty ``document_url`` -- a
          provenance-less copy or a value with no document) cites nothing:
          honest absence, never a fabricated SOUR;
        * a statement with evidence rows contributes one pair per row
          ``(document_url, evidence_text)``, so a claim corroborated by two
          rows on the same sheet yields two visible citations;
        * a statement with a document but no evidence rows contributes
          ``(document_url, "")`` -- the empty ``TEXT`` line is the D028
          visible gap, not a dropped citation.
        """
        seen: list[tuple[str, str]] = []
        for statement in statements:
            url = statement.document_url
            if not url:
                continue
            if statement.evidence:
                for fact_source in statement.evidence:
                    pair = (url, fact_source.evidence_text)
                    if pair not in seen:
                        seen.append(pair)
            else:
                pair = (url, "")
                if pair not in seen:
                    seen.append(pair)
        for url, evidence_text in seen:
            snum = _register_source(url)
            lines.append(f"{level} SOUR @S{snum}@")
            lines.append(f"{level + 1} PAGE {_escape(url)}")
            lines.append(f"{level + 1} DATA")
            _add_text(lines, level + 2, "TEXT", evidence_text)

    def _emit_statement_citations(
        lines: list[str], level: int, person: Person, fields: list[str],
    ) -> None:
        """Cite every document that stated one of ``fields`` (M065/S03).

        ``_emit_citations`` can only cite the WINNING value, because
        ``fact_provenance`` holds one ``FactSource`` per field. The
        statement store (D195) keeps every claim, so a losing document's
        claim stays visible here: a reviewer in Gramps sees that three
        documents state this birth year, not just the one whose value won.

        Dedup is identical to ``_emit_citations`` -- one citation per
        distinct ``(document_url, evidence_text)`` pair across all the
        fields of one fact block -- so a single-document graph still emits
        exactly one citation and the ``@S<n>@`` numbering is unchanged.

        Arrival order is canonical (D193): fields in the caller's order,
        then ``statements_for`` order within each field.
        """
        statements = [
            statement
            for field in fields
            for statement in person.statements_for(field)
        ]
        _emit_citations_for_statements(lines, level, statements)

    lines: list[str] = []

    # HEAD
    lines.append("0 HEAD")
    lines.append("1 SOUR odessa_tool")
    lines.append("2 NAME odessa_tool")
    if tool_sha is not None:
        lines.append(f"1 NOTE tool-sha {tool_sha}")
    lines.append("1 SUBM @SUBM@")
    lines.append("1 GEDC")
    lines.append("2 VERS 5.5.1")
    lines.append("2 FORM LINEAGE-LINKED")
    lines.append("1 CHAR UTF-8")
    lines.append("0 @SUBM@ SUBM")
    _add_text(lines, 1, "NAME", submitter_name)

    # INDI records
    emigration_events_written = 0
    for person in people:
        xref = indi_xref[person.id]
        lines.append(f"0 {xref} INDI")
        # D-10: emit the appropriate GEDCOM name form based on which parts are present.
        # A placeholder given name states that the person was never named --
        # a stillbirth row writes the child's own name column that way -- so
        # the given part is absent for rendering and the surname-only form
        # below is the right GEDCOM shape. Presentation only (section 120.2):
        # the person keeps their node and every fact (INV-03), and
        # ``display_name`` is deliberately left alone because the verdict
        # stable key is built from it (section 120.3).
        g_esc = (
            "" if is_placeholder_name_cell(person.primary_given)
            else _escape(person.primary_given)
        )
        s_esc = _escape(person.primary_surname)
        if g_esc and s_esc:
            name_val = f"{g_esc} /{s_esc}/"
        elif s_esc:
            name_val = f"/{s_esc}/"
        else:
            name_val = f"{g_esc} //"
        _add_text(lines, 1, "NAME", name_val)
        # Additive custom tag (D150): GEDCOM importers ignore unknown
        # _-prefixed attributes, while a cross-crawl tool can bind this
        # INDI back to the same person even after P<n> is renumbered.
        lines.append(f"1 _STID {graph.person_stable_id(person)}")
        # Additive custom tag (M052/S03): the unique within-file record
        # identity. ``_STID`` is the *content* binding and may legitimately
        # repeat -- two same-named people with no birth/death data share
        # one stable id -- so nothing in the file can key a record by it.
        # ``_SID`` is the graph's P<n> handle (what the review export
        # already uses): unique per file, so a consumer can reference one
        # exact INDI record even when two records share a stable id.
        lines.append(f"1 _SID {person.id}")
        kinship_note: str | None = None
        if kinship_map is not None:
            kinship = kinship_map.get(person.id)
            if kinship is not None:
                kinship_tags, kinship_note = _kinship_annotation(
                    graph, root_id, person.id, kinship,
                )
                lines.extend(kinship_tags)
        if person.sex in ("M", "F"):
            lines.append(f"1 SEX {person.sex}")
            # No citation here: SEX has no subordinate structures in GEDCOM
            # 5.5.1 and Gramps rejects one. The same provenance travels in
            # its own INDI NOTE record instead (see
            # _sex_provenance_note_lines), next to the fact it describes.
            sex_note_lines = _sex_provenance_note_lines(person)
            if sex_note_lines:
                _add_text(lines, 1, "NOTE", "\n".join(sex_note_lines))
        if person.birth_year or person.birth_place:
            lines.append("1 BIRT")
            if person.birth_year:
                lines.append(f"2 DATE {_format_gedcom_date(person.birth_year)}")
            if person.birth_place:
                lines.append(f"2 PLAC {_escape(person.birth_place)}")
                _emit_place_enrichment(
                    lines, 2, person.birth_place, enrich_places,
                )
            _emit_statement_citations(
                lines, 2, person, ["birth_year", "birth_place"],
            )
        if person.death_year or person.death_place or person.death_context is not None:
            lines.append("1 DEAT")
            if person.death_year:
                lines.append(f"2 DATE {_format_gedcom_date(person.death_year)}")
            elif (
                person.death_context is not None
                and person.death_context.kind != "missing"
                and person.death_context.year
            ):
                # A missing/disappearance is never a dated death (MEM647),
                # and a real dated death outranks the approximate
                # war-period date, so this branch never adds a second DATE
                # line to the same DEAT.
                lines.append(f"2 DATE {_format_death_context_date(person.death_context.year)}")
            if person.death_place:
                lines.append(f"2 PLAC {_escape(person.death_place)}")
                _emit_place_enrichment(
                    lines, 2, person.death_place, enrich_places,
                )
            if (
                person.death_context is not None
                and person.death_context.war != UNSTATED_WAR
            ):
                # A war-less death remark ("died") carries the honest
                # ``unstated`` sentinel; it is not a cause of death, so no
                # CAUS line is invented for it.
                lines.append(f"2 CAUS {_escape(person.death_context.war)}")
                context_source = person.fact_provenance.get("death_context")
                if context_source is not None:
                    # The verbatim remark, not the parsed reading: it is
                    # what a reviewer re-checks against the document.
                    _add_text(lines, 2, "NOTE", context_source.evidence_text)
            _emit_statement_citations(
                lines, 2, person,
                ["death_year", "death_place", "death_context"],
            )

        # M062/S03: one EMIG event per distinct destination the person's
        # documents state.  The destination is the TYPE (GEDCOM 5.5.1 has
        # no dedicated destination field), the row's recorded place -- when
        # it stated one -- is PLAC, the verbatim row is NOTE, and the
        # multi-SOUR path cites every document that stated it.  A person
        # with no emigration statement emits nothing here, so their record
        # is byte-identical to the pre-M062 writer's.
        for destination, emigration_statements in _emigration_destination_groups(person):
            lines.append(f"1 {_EMIG_TAG}")
            _add_text(lines, 2, "TYPE", f"Emigration to {destination}")
            recorded_place = _emigration_recorded_place(
                person, emigration_statements,
            )
            if recorded_place:
                _add_text(lines, 2, "PLAC", recorded_place)
                _emit_place_enrichment(
                    lines, 2, recorded_place, enrich_places,
                )
            emigration_year = _emigration_year_for(
                person, emigration_statements,
            )
            if emigration_year:
                _add_text(lines, 2, "DATE", emigration_year)
            # One NOTE per distinct verbatim row, so two documents that
            # agree on the destination still show the wording each used.
            note_rows: list[str] = []
            for statement in emigration_statements:
                for source in statement.evidence:
                    if source.evidence_text and source.evidence_text not in note_rows:
                        note_rows.append(source.evidence_text)
            for row_text in note_rows:
                _add_text(lines, 2, "NOTE", row_text)
            _emit_citations_for_statements(
                lines, 2, emigration_statements,
            )
            emigration_events_written += 1

        for fam_id in famc_of_child.get(person.id, []):
            lines.append(f"1 FAMC {fam_xref[fam_id]}")
        for fam_id in fams_of_parent.get(person.id, []):
            lines.append(f"1 FAMS {fam_xref[fam_id]}")

        note_bits: list[str] = list(person.notes)
        if len(person.surnames) > 1 or len(person.given_names) > 1:
            note_bits.append(
                "Also seen as: "
                + ", ".join(sorted(f"{g} {s}" for g in person.given_names for s in person.surnames))
            )
        for src in person.sources:
            note_bits.append(f"Source: {src}")
        note_bits.extend(indi_extra_notes.get(person.id, []))
        if note_bits:
            _add_text(lines, 1, "NOTE", "\n".join(note_bits))
        if kinship_note is not None:
            # Its own NOTE record, not a CONT line appended to the evidence
            # block: the kinship line is a classification, not provenance.
            _add_text(lines, 1, "NOTE", kinship_note)

    # FAM records
    for fam in families:
        xref = fam_xref[fam.id]
        lines.append(f"0 {xref} FAM")
        if fam.husb_id:
            lines.append(f"1 HUSB {indi_xref[fam.husb_id]}")
        if fam.wife_id:
            lines.append(f"1 WIFE {indi_xref[fam.wife_id]}")
        if fam.marriage_year or fam.marriage_place:
            lines.append("1 MARR")
            if fam.marriage_year:
                lines.append(f"2 DATE {_format_gedcom_date(fam.marriage_year)}")
            if fam.marriage_place:
                lines.append(f"2 PLAC {_escape(fam.marriage_place)}")
                _emit_place_enrichment(
                    lines, 2, fam.marriage_place, enrich_places,
                )
            _emit_citations(lines, 2, fam.marriage_provenance, ["marriage_year", "marriage_place"])
        for child_id in fam.child_ids:
            lines.append(f"1 CHIL {indi_xref[child_id]}")
        notes = fam_notes.get(fam.id, [])
        if notes:
            _add_text(lines, 1, "NOTE", "\n".join(notes))

    # SOUR records — one per distinct cited document URL, in citation order
    for url, snum in sorted(source_index.items(), key=lambda x: x[1]):
        lines.append(f"0 @S{snum}@ SOUR")
        _add_text(lines, 1, "TITL", url)

    lines.append("0 TRLR")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # M062/S03 observability: the count of EMIG events this file carries.
    # A number only -- no person, place or destination (INV-05 review
    # discipline, the same rule the extraction count line follows).  A run
    # with no emigration stays quiet at INFO; the zero is still on the
    # DEBUG record for a file-handler run.
    if emigration_events_written:
        _log.info(
            "GEDCOM emigration events written: %d", emigration_events_written,
        )
    else:
        _log.debug("GEDCOM emigration events written: 0")


def gedcom_blood_relatives_ids(graph: PersonGraph, root_id: str) -> set[str]:
    """The *blood-relatives* export scope: the origin, every blood relative
    and every affinal spouse.

    The membership rule is exactly :func:`kinship.kinship_dot_member_ids`
    -- ``degree is not None`` (which includes the origin as ``self``) plus
    the people whose only kinship category is ``affinal`` (a spouse of a
    blood relative). Sharing that one rule with the ``*_kinship.dot`` file
    and the milestone's kinship census is what keeps all four exports from
    disagreeing about who counts as a blood relative.

    Deliberately narrower than :func:`gedcom_blood_spouse_parents_ids`: a
    spouse's own parents are *not* blood relatives of the origin and stay
    out unless the caller asks for them. A family with no blood/affinal
    member never contributes, so an unrelated household elsewhere in the
    crawl cannot leak in.

    Read-only: :func:`kinship.kinship_of` is memoized on the graph, nothing
    here mutates a Person, an edge or a version counter. ``root_id`` need
    not exist in the graph; the result then degenerates to ``{root_id}``.
    """
    return kinship_dot_member_ids(kinship_of(graph, root_id), root_id)


def gedcom_blood_spouse_parents_ids(
    graph: PersonGraph,
    root_id: str,
    min_confidence: float = 0.5,
) -> set[str]:
    """The *blood-spouse-parents* export scope: the blood-relatives set
    plus every parent of an affinal spouse.

    An affinal spouse's recorded parents are the one step beyond the
    blood-relatives set that a reviewer almost always needs: without them
    the spouse appears in the file with no family of origin at all. Only a
    ``parent-child`` edge whose *child* is affinal qualifies -- a blood
    relative's own parents are already blood, and a parent of anyone else
    (a sibling-in-law's children, an unrelated household) is reachable only
    through the family closure variant, never here.

    Families come from :meth:`PersonGraph.families` at ``min_confidence``
    (the same threshold the file writer uses), so the extra people are
    exactly parents of families that Siedkamp actually become FAM records. A
    sub-threshold parent-child edge contributes nobody -- promoting it
    would add a lone INDI whose only link to the scope is an edge the
    writer deliberately refuses to assert.

    Read-only, exactly like :func:`gedcom_blood_relatives_ids`; the
    returned set is always a superset of it.
    """
    kinship_map = kinship_of(graph, root_id)
    scoped = kinship_dot_member_ids(kinship_map, root_id)
    affinal_ids = {
        person_id for person_id, kinship in kinship_map.items() if kinship.affinal
    }
    if not affinal_ids:
        return scoped
    for family in graph.families(min_confidence=min_confidence):
        if affinal_ids.isdisjoint(family.child_ids):
            continue
        scoped.update(pid for pid in (family.husb_id, family.wife_id) if pid)
    return scoped


def _family_closure(
    graph: PersonGraph,
    seed: set[str],
    min_confidence: float,
) -> set[str]:
    """The seed plus every member of a family that already holds a seed
    member.

    GEDCOM FAM records link HUSB/WIFE/CHIL to INDI records, so exporting a
    scope's *people* without the rest of a family they sit in leaves
    dangling structure (a child whose only recorded family is dropped, a
    spouse whose marriage vanishes).

    This is a *single* pass over the families, deliberately not a fixed
    point. A non-kin person enters only because they belong to a family one
    of the seed people belongs to (the spouse's own parents and siblings,
    the children of a seed person's marriage); their *other* families are a
    different household and are not swept in. The membership test is always
    against ``seed``, never the growing closure, so a person pulled in as a
    family member cannot pull in their own other families and the result
    cannot depend on the order the families come back in.

    Read-only: nothing here mutates the graph. An empty seed yields an
    empty closure; the resolvers above always include at least the origin,
    so that only happens if a caller asks for it directly.
    """
    closure = set(seed)
    for family in graph.families(min_confidence=min_confidence):
        members = {pid for pid in (family.husb_id, family.wife_id) if pid}
        members.update(family.child_ids)
        if members & seed:
            closure |= members
    return closure


def gedcom_kinship_closure_ids(
    graph: PersonGraph,
    root_id: str,
    min_confidence: float = 0.5,
) -> set[str]:
    """The ``_kinship.ged`` scope: the family closure of the
    blood-relatives set.

    ``_kinship.ged`` *is* the blood-relatives closure -- there is no
    separate ``_blood_relatives_closure.ged`` file, and this function is
    the one name for that population.

    On the reference corpus the slice plan measures 632 people across 245
    families from ~407 blood relatives -- the extra ~225 being the non-kin
    halves of those families -- rather than the whole crawl.

    Read-only; an absent ``root_id`` degenerates to ``{root_id}`` (an empty
    scope), never an error.
    """
    return _family_closure(
        graph, gedcom_blood_relatives_ids(graph, root_id), min_confidence,
    )


def gedcom_blood_spouse_parents_closure_ids(
    graph: PersonGraph,
    root_id: str,
    min_confidence: float = 0.5,
) -> set[str]:
    """The family closure of the blood-spouse-parents set.

    Same single-pass rule as :func:`gedcom_kinship_closure_ids`, applied to
    the wider 463-person seed: adding a spouse's parents brings their
    households with them (the spouse's other parent, the spouse's siblings),
    which is why the closure measures 749 on the reference corpus rather than
    632 plus exactly the added parents.

    Read-only; an absent ``root_id`` degenerates to ``{root_id}``.
    """
    return _family_closure(
        graph, gedcom_blood_spouse_parents_ids(graph, root_id, min_confidence),
        min_confidence,
    )


def kinship_family_closure_ids(
    graph: PersonGraph,
    root_id: str,
    min_confidence: float = 0.5,
) -> set[str]:
    """Backwards-compatible name for :func:`gedcom_kinship_closure_ids`.

    ``cli.py`` and the existing kinship-file tests call this name for the
    ``_kinship.ged`` scope. It delegates rather than re-implementing the
    rule, so the two names can never drift apart.
    """
    return gedcom_kinship_closure_ids(graph, root_id, min_confidence)
