"""Data models shared across the crawl/extraction/graph/export pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal, Optional

RelationType = Literal["parent-child", "spouse", "sibling"]


@dataclass
class SearchHit:
    """One result entry from an ODESSA search."""

    search_name: str = ""
    category: str = ""
    title: str = ""
    snippet: str = ""
    document_url: str = ""
    places_found: str = ""
    dates_found: str = ""
    names_found: str = ""
    source_query: str = ""
    retrieved_at: str = ""


@dataclass
class Person:
    """A person node in the family graph.

    A person may accumulate multiple given-name/surname spellings as more
    sources are found; ``primary_given``/``primary_surname`` are the
    spelling used when the person was first created.
    """

    id: str
    primary_given: str
    primary_surname: str
    given_names: set[str] = field(default_factory=set)
    surnames: set[str] = field(default_factory=set)
    sex: Optional[str] = None
    birth_year: Optional[str] = None
    birth_place: Optional[str] = None
    death_year: Optional[str] = None
    death_place: Optional[str] = None
    notes: list[str] = field(default_factory=list)
    sources: list[str] = field(default_factory=list)
    depth_discovered: int = 0
    # Per vital-fact field (birth_year, birth_place, death_year,
    # death_place, sex): which document supplied the value that won the
    # merge, and the matched source text that states it (R015/R016).
    # Populated only through PersonGraph.merge_person_attrs' fact_sources
    # argument, exactly when a value actually wins the merge; a field
    # whose winning value arrived without provenance is simply absent
    # from here (never fabricated).
    fact_provenance: dict[str, FactSource] = field(default_factory=dict)

    def display_name(self) -> str:
        return f"{self.primary_given} {self.primary_surname}".strip()


@dataclass
class Evidence:
    """The source text/location a relationship claim was extracted from.

    ``note`` carries a parser-added provenance annotation that is NOT
    part of ``snippet_text`` -- the snippet stays a plain substring of
    the stored response text, the note is display-only context.
    """

    document_url: str
    search_name: str
    category: str
    snippet_text: str
    pattern_name: str
    note: str = ""


@dataclass
class FactSource:
    """The document a vital-fact value came from and the matched source
    text that states it (R015/R016).

    ``evidence_text`` is the matched row when the parser could isolate
    one (a family-sheet or register row), the block snippet where it
    could not (D030: row where isolable, block snippet elsewhere), and
    the empty string when the layer that supplied the value had no text
    to attribute -- an honest gap, exported as an empty TEXT line rather
    than a fabricated citation.

    ``note`` carries parser-added provenance annotations that are NOT
    part of the source text (e.g. a surname-inference marker): it is
    exported and displayed next to the evidence, but never participates
    in matching the snippet against the stored document text.
    """

    document_url: str
    evidence_text: str
    note: str = ""


@dataclass
class Relationship:
    """A typed edge between two people.

    For ``parent-child``, ``person_a`` is the parent and ``person_b`` is
    the child. For ``spouse``/``sibling`` the edge is symmetric.
    """

    type: RelationType
    person_a: str
    person_b: str
    confidence: float
    evidence: Evidence


@dataclass
class RelationCandidate:
    """A relative mention pulled out of document text by extraction.py,
    before it has been resolved into a Person / Relationship pair."""

    raw_name: str
    relation_type: RelationType
    role: str
    confidence: float
    pattern_name: str
    evidence_snippet: str
    document_url: str
    # The named relative's own birth data, when the source directly
    # provides it (e.g. a family-group-sheet spouse row) -- lets identity
    # matching split two different same-named people apart instead of
    # blending them, the same way it already does for parent-child
    # facts. None for prose-pattern matches, which never carry this.
    birth_year: str | None = None
    birth_place: str | None = None
    # D074 record-context birth data, identity-resolution ONLY: the birth
    # data stated for this canonical name elsewhere in the same record,
    # attached at emission when the mention's own row states none (own
    # data always wins). Never merged into person attributes, never cited
    # as evidence, never exported. None for prose-pattern matches (which
    # carry no sheet/row to key a record-context lookup against).
    context_birth_year: str | None = None
    context_birth_place: str | None = None
    # A register child row's own birth year when this candidate is the
    # row's parent-couple spouse derivation (register_spouse). It lets the
    # crawl apply the same parent-vs-child sanity check that already
    # rejects the row's register_child edge, so an impossible parent is
    # not still married to the other parent (M046/S01). None for every
    # other pattern, including family-sheet spouse rows.
    register_child_birth_year: str | None = None


@dataclass
class FamilyGroup:
    """A derived GEDCOM-shaped family unit: zero or one husband, zero or
    one wife, zero or more children. Partial families (missing a spouse)
    are valid and expected given messy source data."""

    id: str
    husb_id: Optional[str] = None
    wife_id: Optional[str] = None
    child_ids: list[str] = field(default_factory=list)
    confidence: float = 0.0
    notes: list[str] = field(default_factory=list)
    marriage_year: Optional[str] = None
    marriage_place: Optional[str] = None
    # Per marriage field (marriage_year, marriage_place): which document
    # supplied the value that won the merge, and the matched source text
    # that states it (R016/R031) -- the family-level analogue of
    # Person.fact_provenance, carried from PersonGraph._marriage_provenance
    # so the GEDCOM MARR path can emit SOUR/PAGE/TEXT citations.
    # Populated only for fields whose winning value actually recorded
    # provenance; a field absent from here is an honest gap.
    marriage_provenance: dict[str, FactSource] = field(default_factory=dict)
