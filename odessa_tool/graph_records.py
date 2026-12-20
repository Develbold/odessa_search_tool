"""Constants, edge and claim records, and relationship construction shared by the person graph."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal

from .models import (
    Evidence,
    Person,
    RelationCandidate,
    Relationship,
)
from .sanity import MAX_MOTHER_CHILD_GAP_YEARS
from .graph_identity_keys import (
    _mint_name_statements,
)


Lineage = Literal["self", "ancestor", "descendant", "collateral", "unconnected"]


MAX_PARENTS_PER_CHILD = 2


#: A person with more than this many DISTINCT spouse identities is the
#: measured same-name fusion signal, not an ordinary remarriage. Two
#: spouses stay allowed (a real remarriage, including one whose children
#: carry no dates); a third is withheld unless the childbearing rule can
#: justify splitting the extra union onto its own identity (M044/S02).
MAX_DISTINCT_SPOUSES = 2


#: Two marriages of one person to spouses who are ancestor and descendant of
#: each other and recorded within this many years are one marriage register
#: event whose groom resolved to the wrong generation (M069/S02), not a
#: second marriage. A legitimate serial remarriage into the same family --
#: a widow marrying the son years later -- sits outside this window.
MAX_SPOUSE_GENERATION_YEAR_DELTA = 1


#: M077: the same-content duplicate collapse's evidence classes. Each names
#: the positive link proving two same-name identities are one person's
#: records, so a merge decision says WHY it merged rather than only which
#: guard it passed.
IDENTITY_EVIDENCE_EXACT = "exact-content"


IDENTITY_EVIDENCE_FRAGMENT = "fragment"


IDENTITY_EVIDENCE_UNION = "union-halves"


#: M077: a spouse edge moved onto a surviving identity by a duplicate merge
#: is withheld when the two stated birth years are farther apart than this.
#: Reuses the mother/child biological bound sanity.py already owns rather
#: than inventing a new plausibility number: a gap this wide cannot be one
#: marriage, and a missing year on either side is silence, never a refusal.
MAX_MOVED_SPOUSE_BIRTH_GAP_YEARS = MAX_MOTHER_CHILD_GAP_YEARS


# How far an edge moves you between generations, walking person_a ->
# person_b. Parent-child edges always point parent -> child (see
# build_relationship), so following one lands a generation *younger*.
# Spouse and sibling edges move sideways within one generation -- which
# is why a generation cap alone does not bound a crawl: a chain of
# marriages can run arbitrarily far without ever leaving generation 0.
_GENERATION_DELTA: dict[str, int] = {"parent-child": -1, "spouse": 0, "sibling": 0}


# M061/S02: a father's two recorded unions are CONCURRENT -- two same-named
# men rather than one man with two wives -- only when both unions hold at
# least this many dated children AND their childbearing windows either share
# more than one calendar year or have a birth of one union strictly between
# the earliest and latest birth of the other (interleaved births). A single
# shared year with no interleaving is the documented remarriage guard: a
# second wife whose first child arrives the year the first wife's last child
# was born is adjacent, not evidence of two men. This is the same predicate
# and threshold the M061/S01 census (``scripts/report_identity_defects.py``)
# measured the corpus with, so the split acts on exactly the shape the
# before/after counter counts -- the split itself is narrower (it also
# requires both co-parents RECORDED, see the pass docstring).
MIN_DATED_CHILDREN_PER_CONCURRENT_UNION = 2


@dataclass(frozen=True)
class FamilyConsistencyChange:
    """One post-crawl family-consistency correction (M050/S05 T03).

    A DEBUG-ledger record only: person ids, a reason code and the stated
    years that justified the move -- never a name or document text, so the
    line is safe to paste into a bug report verbatim (INV-05). The crawl
    logs one line per change; the dataclass exists so a test can assert on
    the decisions as data rather than scraping log text.
    """

    action: str
    reason: str
    person_id: str
    related_ids: tuple[str, ...] = ()
    birth_year: str | None = None
    death_year: str | None = None


@dataclass(frozen=True)
class DeferredParentChildClaim:
    """A stated parent-child edge the crawl refused because the parent's
    currently recorded death precedes the child's birth (M081/S03).

    The crawl-time refusal is order-dependent: the same family read in
    another order records the edge before the death is known, and a later
    document can prove the death false. Keeping the exact edge (both endpoint
    ids, the row's own evidence and statement) lets the post-crawl retraction
    reconsider it without re-deriving an identity from a display name. The
    ``note`` is the INV-03 explanation written on the child at refusal time,
    removed again when the edge is restored. This is crawl-session state on
    the graph, consumed by one ``reconcile_family_consistency`` call and never
    exported.
    """
    relationship: Relationship
    note: str


# Pinned to the name the graph's log consumers filter on (odessa_mcp, the
# caplog-based tests); __name__ here would be this module, not graph.
logger = logging.getLogger("odessa_tool.graph")


# Roles where the *captured* name is the parent and the subject is the child.
_SUBJECT_IS_CHILD_ROLES = {"subject-is-child", "father-is-object", "mother-is-object"}


_SUBJECT_IS_PARENT_ROLES = {"subject-is-parent-list"}


_SYMMETRIC_ROLES = {"subject-is-spouse", "subject-is-sibling"}


_ROLE_TO_RELATION_LABEL = {
    "subject-is-spouse": "spouse",
    "subject-is-sibling": "sibling",
}


def _symmetric_endpoint_order(a_id: str, b_id: str) -> tuple[str, str]:
    """Canonical (person_a, person_b) for a symmetric relationship
    (sibling/spouse): numeric id order, so the same pair always maps to
    the same directed edge and, downstream, the same fact_id -- regardless
    of which endpoint happened to be the search subject when the edge was
    discovered.  Person ids are ``P<n>`` (see :meth:`PersonGraph._new_id`),
    so the numeric suffix is the stable order key."""
    return (a_id, b_id) if int(a_id[1:]) <= int(b_id[1:]) else (b_id, a_id)


def build_relationship(subject: Person, relative: Person, candidate: RelationCandidate) -> Relationship:
    """Decide edge direction from the candidate's role and build the
    Relationship. Parent-child edges always point parent -> child; sibling
    and spouse edges are symmetric, so their endpoints are stored in
    canonical (numeric id) order to keep one relationship from producing
    two direction-dependent edges and fact_ids.

    A spouse edge also records the candidate's own stated reading on its
    Evidence (M060/S03): ``candidate_person_id`` names the endpoint the
    mention resolved onto and ``candidate_birth_year``/``_place`` carry
    the row's own birth data -- never the D074 record-context fallback,
    which says nothing about this row. The post-crawl spouse repair reads
    that provenance after a later document has split the same-name group
    further; without it the edge has no record of which person its source
    row described. Non-spouse edges leave the fields None."""
    _mint_name_statements(relative, candidate)
    evidence = Evidence(
        document_url=candidate.document_url,
        search_name=subject.display_name(),
        category="",
        snippet_text=candidate.evidence_snippet,
        pattern_name=candidate.pattern_name,
        candidate_person_id=relative.id if candidate.relation_type == "spouse" else None,
        candidate_birth_year=(
            candidate.birth_year if candidate.relation_type == "spouse" else None
        ),
        candidate_birth_place=(
            candidate.birth_place if candidate.relation_type == "spouse" else None
        ),
    )

    if candidate.role in _SUBJECT_IS_CHILD_ROLES:
        person_a, person_b = relative.id, subject.id  # parent, child
    elif candidate.role in _SUBJECT_IS_PARENT_ROLES:
        person_a, person_b = subject.id, relative.id  # parent, child
    else:
        person_a, person_b = _symmetric_endpoint_order(subject.id, relative.id)

    return Relationship(
        type=candidate.relation_type,
        person_a=person_a,
        person_b=person_b,
        confidence=candidate.confidence,
        evidence=evidence,
    )
