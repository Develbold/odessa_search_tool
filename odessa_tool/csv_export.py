"""Flat tabular (CSV) export -- a plain-spreadsheet view of everything
the crawl found, including data (birth/death years and places, low-
confidence candidates) that doesn't fit cleanly into GEDCOM's structural
FAM/INDI model. Two files: one row per person, one row per relationship
(directed edge) with its full evidence."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from .graph import PersonGraph
from .models import Person


#: The per-field statement-source columns appended after ``sources``
#: (D196). ``sex`` is deliberately excluded from the widened CSV: the
#: review export's statement block covers it, and the CSV reviewer only
#: needs the dated factual fields that can disagree. ``death_context`` and
#: ``emigration_destination`` (M062/S01) are included because both are
#: compound/non-date claims a reviewer must be able to compare per
#: document, exactly like the dated facts.
_STATEMENT_SOURCE_FIELDS: tuple[str, ...] = (
    "birth_year",
    "birth_place",
    "death_year",
    "death_place",
    "death_context",
    "emigration_destination",
    "emigration_year",
)


def _statement_sources_cell(person: Person, field_name: str) -> str:
    """One field's statements as a JSON array in arrival order (D196).

    Each entry names the stating document, the raw stated text and whether
    that statement currently supplies the derived scalar.  Evidence text is
    deliberately omitted (D196) -- the statements are here to let a reviewer
    see agreement/disagreement per field, not to duplicate the GEDCOM TEXT
    payload.  ``value`` is the raw stated text (never a normalized scalar,
    MEM990), so a ``death_context`` renders as its ``display_value()``
    string.  Arrival order is canonical (D193), so no ``sort_keys``.
    """
    entries = [
        {
            "url": statement.document_url,
            "value": statement.value_text(),
            "winner": person.winner.get(field_name) == statement.statement_id,
        }
        for statement in person.statements_for(field_name)
    ]
    return json.dumps(entries, ensure_ascii=False)


def _write_people_csv(graph: PersonGraph, path: Path, min_confidence_for_structural_fam: float) -> None:
    """Father/mother/spouse columns come from ``graph.families()`` --
    the same confidence-gated structural grouping GEDCOM's FAMC/FAMS
    links use -- so they show only relationships confident enough to be
    asserted as fact. Lower-confidence parent/spouse candidates are
    still fully present in the relationships CSV, just not summarized
    here."""
    families = graph.families(min_confidence=min_confidence_for_structural_fam)

    def name_of(person_id: str) -> str:
        return graph.get_person(person_id).display_name()

    father_of: dict[str, str] = {}
    mother_of: dict[str, str] = {}
    spouses_of: dict[str, list[str]] = {}
    for fam in families:
        for child_id in fam.child_ids:
            if fam.husb_id:
                father_of[child_id] = name_of(fam.husb_id)
            if fam.wife_id:
                mother_of[child_id] = name_of(fam.wife_id)
        if fam.husb_id and fam.wife_id:
            spouses_of.setdefault(fam.husb_id, []).append(name_of(fam.wife_id))
            spouses_of.setdefault(fam.wife_id, []).append(name_of(fam.husb_id))

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "id", "stable_id", "given_name", "surname", "other_given_names", "other_surnames",
            "father", "mother", "spouses",
            "sex", "birth_year", "birth_place", "death_year", "death_place",
            "depth_discovered", "notes", "sources",
            *[f"{field}_sources" for field in _STATEMENT_SOURCE_FIELDS],
        ])
        for person in sorted(graph.people(), key=lambda p: p.id):
            writer.writerow([
                person.id,
                # The path-independent content id (D150), additive beside
                # the in-run P<n> handle: a re-crawl renumbers P<n> but
                # resolves the same person through this column.
                graph.person_stable_id(person),
                person.primary_given,
                person.primary_surname,
                "; ".join(sorted(person.given_names - {person.primary_given})),
                "; ".join(sorted(person.surnames - {person.primary_surname})),
                father_of.get(person.id, ""),
                mother_of.get(person.id, ""),
                "; ".join(spouses_of.get(person.id, [])),
                person.sex or "",
                person.birth_year or "",
                person.birth_place or "",
                person.death_year or "",
                person.death_place or "",
                person.depth_discovered,
                # Everything the crawl flagged for review: identity
                # splits, sanity violations, and sources contradicting
                # each other. Without this column the CSV silently looks
                # as authoritative as a clean record.
                " | ".join(person.notes),
                "; ".join(person.sources),
                *[_statement_sources_cell(person, field) for field in _STATEMENT_SOURCE_FIELDS],
            ])


def _write_relationships_csv(graph: PersonGraph, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow([
            "person_a_id", "person_a_name", "relation_type", "person_b_id", "person_b_name",
            "confidence", "pattern", "document_url", "evidence_snippet",
        ])
        for rel in graph.relationships():
            person_a = graph.get_person(rel.person_a)
            person_b = graph.get_person(rel.person_b)
            writer.writerow([
                rel.person_a,
                person_a.display_name(),
                rel.type,
                rel.person_b,
                person_b.display_name(),
                f"{rel.confidence:.2f}",
                rel.evidence.pattern_name,
                rel.evidence.document_url,
                rel.evidence.snippet_text,
            ])


def export_csv(
    graph: PersonGraph,
    people_path: Path,
    relationships_path: Path,
    min_confidence_for_structural_fam: float = 0.5,
) -> None:
    _write_people_csv(graph, people_path, min_confidence_for_structural_fam)
    _write_relationships_csv(graph, relationships_path)
