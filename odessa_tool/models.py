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


@dataclass(frozen=True)
class DeathContext:
    """A war-death context parsed out of a remark (M045/S01).

    A remark such as ``d. in WW`` or ``vermisst im 1. Weltkrieg`` states
    more than a date: it says the person died, was killed, or went
    missing in a particular war, sometimes with a year or range.  This
    value object carries that reading without pretending it is a dated
    death -- ``year`` is the stated year/range string (``None`` when the
    remark states none) and is deliberately never merged into
    ``Person.death_year``: a ``missing`` remark is a disappearance, not
    a dated death.

    ``war`` is ``"World War I"`` or ``"World War II"``; ``kind`` is
    ``"died"``, ``"killed"``, ``"missing"`` or ``"captivity"``.
    Frozen so a parsed context can be shared verbatim between documents
    and merge attempts without one subject's reading leaking into
    another's.
    """

    war: str
    kind: str
    year: Optional[str] = None

    def display_value(self) -> str:
        """The canonical, name-free serialization of this context.

        ``"<war>|<kind>|<year or empty>"`` -- e.g.
        ``"World War I|killed|1918"`` or ``"World War I|missing|"``.
        The review index exports exactly this string as the
        ``death_context`` fact's value, and the harness derives the same
        string when replaying, so a recorded verdict's value compares
        byte-for-byte against the replayed derivation.  Carries no
        given/surname and no verbatim remark (INV-05 review discipline).
        """
        return f"{self.war}|{self.kind}|{self.year or ''}"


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
    # Structured war-death reading of a remark, when one was recognized
    # (M045).  ``death_kind`` duplicates ``death_context.kind`` for the
    # common case where a consumer wants the bare kind; both stay None
    # for a plain death, so existing output is unchanged.  First-wins
    # merge provenance lives in ``fact_provenance`` via crawl.py.
    death_context: Optional[DeathContext] = None
    death_kind: Optional[str] = None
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
    # Same-name spouse-endpoint provenance (M060/S03). On a spouse edge
    # built from a RelationCandidate, these carry the candidate's OWN
    # stated reading -- which person the mention resolved onto and the
    # birth data its row stated for that person. They are identity
    # provenance only: never merged into person attributes, never cited
    # as a fact, never exported as evidence text. The post-crawl
    # ``reconcile_family_consistency`` spouse repair reads them to decide
    # whether the endpoint the edge was resolved onto still matches the
    # row, after a later document has split the same-name group further.
    # ``candidate_person_id`` is the endpoint the mention resolved onto
    # when the edge was built (so the repair never has to guess which side
    # of the symmetric edge the row describes); the two data fields are
    # the candidate's own birth data only -- record-context data (D074) is
    # deliberately excluded because it states nothing about this row.
    candidate_person_id: str | None = None
    candidate_birth_year: str | None = None
    candidate_birth_place: str | None = None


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
    # Explicit endpoint identity for the named relative (M050/S03). Folded
    # into get_or_create_person exactly like PersonFact.identity_suffix:
    # the crawl prefers it over resolving identity from the candidate's
    # birth data, so a date-less register row still lands on the identity
    # its stable signal (the resolved parent pair) describes instead of
    # fusing onto whichever same-named node is the default. Never
    # displayed, exported, or merged into person attributes -- resolution
    # only, like every other identity suffix. None for prose-pattern
    # matches and for rows whose own birth data is the identity signal.
    identity_suffix: str | None = None
    # Provenance of ``identity_suffix``: "birth-data" | "parent-pair" |
    # "birth-data-conflict". Diagnostic only (the ledger line and tests
    # read it); it never selects an identity by itself.
    identity_source: str | None = None
    # How a register parent-cell candidate matched the subject's name
    # (M050/S04). "exact" means the cell's resolved full name normalizes
    # to the subject's full name byte-for-byte (``normalize_name``, no
    # variant-table folding); "variant" means it only matched through the
    # variant table, so the edge still needs corroboration before crawl
    # admits it. None for every non-register-parent-cell candidate.
    parent_match_mode: str | None = None
    # The row's OTHER parent when ``parent_match_mode == "variant"`` -- the
    # couple the variant-matched parent cell belongs to, so crawl can
    # corroborate the edge against a couple the graph already records (or
    # against the row's positively matched child). None for exact matches
    # and for every other pattern.
    co_parent_name: str | None = None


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
