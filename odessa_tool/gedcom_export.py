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
"""

from __future__ import annotations

import re
from pathlib import Path

from .graph import PersonGraph
from .models import Person, Relationship

_MAX_LINE_VALUE_LEN = 200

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


def write_gedcom(
    graph: PersonGraph,
    path: Path,
    min_confidence_for_structural_fam: float = 0.5,
    submitter_name: str = "odessa_tool",
    only_person_ids: set[str] | None = None,
) -> None:
    """Write ``graph`` to a GEDCOM file at ``path``.

    ``only_person_ids``, when given, restricts the export to that subset
    (e.g. ``graph.connected_people(root_id)``) -- used for the
    subject-relatives-only export, which drops same-named people whose
    documents never actually linked back to the crawl subject. A family
    is kept only when every member (husband/wife/children) is in the
    subset; by construction of connected_people this is equivalent to
    "any member is in the subset", since two people sharing a family
    edge are always in the same connected component together."""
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

    lines: list[str] = []

    # HEAD
    lines.append("0 HEAD")
    lines.append("1 SOUR odessa_tool")
    lines.append("2 NAME odessa_tool")
    lines.append("1 SUBM @SUBM@")
    lines.append("1 GEDC")
    lines.append("2 VERS 5.5.1")
    lines.append("2 FORM LINEAGE-LINKED")
    lines.append("1 CHAR UTF-8")
    lines.append("0 @SUBM@ SUBM")
    _add_text(lines, 1, "NAME", submitter_name)

    # INDI records
    for person in people:
        xref = indi_xref[person.id]
        lines.append(f"0 {xref} INDI")
        # D-10: emit the appropriate GEDCOM name form based on which parts are present.
        g_esc = _escape(person.primary_given)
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
        if person.sex in ("M", "F"):
            lines.append(f"1 SEX {person.sex}")
            _emit_citations(lines, 2, person.fact_provenance, ["sex"])
        if person.birth_year or person.birth_place:
            lines.append("1 BIRT")
            if person.birth_year:
                lines.append(f"2 DATE {_format_gedcom_date(person.birth_year)}")
            if person.birth_place:
                lines.append(f"2 PLAC {_escape(person.birth_place)}")
            _emit_citations(lines, 2, person.fact_provenance, ["birth_year", "birth_place"])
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
            if person.death_context is not None:
                lines.append(f"2 CAUS {_escape(person.death_context.war)}")
                context_source = person.fact_provenance.get("death_context")
                if context_source is not None:
                    # The verbatim remark, not the parsed reading: it is
                    # what a reviewer re-checks against the document.
                    _add_text(lines, 2, "NOTE", context_source.evidence_text)
            _emit_citations(
                lines, 2, person.fact_provenance,
                ["death_year", "death_place", "death_context"],
            )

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
