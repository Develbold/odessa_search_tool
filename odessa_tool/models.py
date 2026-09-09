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

    def display_name(self) -> str:
        return f"{self.primary_given} {self.primary_surname}".strip()


@dataclass
class Evidence:
    """The source text/location a relationship claim was extracted from."""

    document_url: str
    search_name: str
    category: str
    snippet_text: str
    pattern_name: str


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
