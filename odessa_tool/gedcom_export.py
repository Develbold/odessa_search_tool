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

from pathlib import Path

from .graph import PersonGraph
from .models import Person, Relationship

_MAX_LINE_VALUE_LEN = 200


def _escape(text: str) -> str:
    return text.replace("@", "@@")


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


def _format_provenance(rel: Relationship) -> str:
    return (
        f"[{rel.type}, confidence {rel.confidence:.2f}, pattern "
        f"{rel.evidence.pattern_name}] source: {rel.evidence.document_url} "
        f"-- \"{rel.evidence.snippet_text}\""
    )


def write_gedcom(
    graph: PersonGraph,
    path: Path,
    min_confidence_for_structural_fam: float = 0.5,
    submitter_name: str = "odessa_tool",
) -> None:
    people = sorted(graph.people(), key=lambda p: p.id)
    families = graph.families(min_confidence=min_confidence_for_structural_fam)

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
        indi_extra_notes.setdefault(person_id, []).append(text)

    for rel in graph.relationships():
        fam_id = None
        if rel.type == "spouse":
            fam_id = spouse_fam_of_pair.get(frozenset({rel.person_a, rel.person_b}))
        elif rel.type == "parent-child":
            fam_id = parent_child_fam_of.get((rel.person_a, rel.person_b))

        if fam_id is not None and rel.confidence >= min_confidence_for_structural_fam:
            fam_notes[fam_id].append(_format_provenance(rel))
        else:
            note = f"Unverified/unstructured relationship candidate: {_format_provenance(rel)}"
            note_on_indi(rel.person_a, note)
            note_on_indi(rel.person_b, note)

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
        _add_text(lines, 1, "NAME", f"{_escape(person.primary_given)} /{_escape(person.primary_surname)}/")
        if person.sex in ("M", "F"):
            lines.append(f"1 SEX {person.sex}")
        if person.birth_year or person.birth_place:
            lines.append("1 BIRT")
            if person.birth_year:
                lines.append(f"2 DATE {_escape(person.birth_year)}")
            if person.birth_place:
                lines.append(f"2 PLAC {_escape(person.birth_place)}")
        if person.death_year or person.death_place:
            lines.append("1 DEAT")
            if person.death_year:
                lines.append(f"2 DATE {_escape(person.death_year)}")
            if person.death_place:
                lines.append(f"2 PLAC {_escape(person.death_place)}")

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
        for child_id in fam.child_ids:
            lines.append(f"1 CHIL {indi_xref[child_id]}")
        notes = fam_notes.get(fam.id, [])
        if notes:
            _add_text(lines, 1, "NOTE", "\n".join(notes))

    lines.append("0 TRLR")

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
