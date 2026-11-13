"""The in-memory family graph: people, relationships, and family-group
derivation for GEDCOM export.

Backed by ``networkx.MultiDiGraph`` so multiple independent pieces of
evidence for the same relationship pair can coexist as separate edges
(each with its own confidence/source), rather than collapsing them. This
is also the object exported wholesale as GraphML/DOT/PNG -- the "graph of
all data" deliverable, distinct from the (confidence-gated) GEDCOM file.
"""

from __future__ import annotations

import logging
import re
from collections import deque
from dataclasses import dataclass
from typing import Iterable, Literal

import networkx as nx

from . import person_identity
from .models import Evidence, FactSource, FamilyGroup, Person, RelationCandidate, RelationType, Relationship

Lineage = Literal["self", "ancestor", "descendant", "collateral", "unconnected"]
from .normalization import (
    VariantTable,
    canonical_place,
    normalize_display_casing,
    normalize_name,
    normalize_place,
    person_identity_key,
)
from .sanity import check_parent_child, parse_date

MAX_PARENTS_PER_CHILD = 2

#: A person with more than this many DISTINCT spouse identities is the
#: measured same-name fusion signal, not an ordinary remarriage. Two
#: spouses stay allowed (a real remarriage, including one whose children
#: carry no dates); a third is withheld unless the childbearing rule can
#: justify splitting the extra union onto its own identity (M044/S02).
MAX_DISTINCT_SPOUSES = 2

# How far an edge moves you between generations, walking person_a ->
# person_b. Parent-child edges always point parent -> child (see
# build_relationship), so following one lands a generation *younger*.
# Spouse and sibling edges move sideways within one generation -- which
# is why a generation cap alone does not bound a crawl: a chain of
# marriages can run arbitrarily far without ever leaving generation 0.
_GENERATION_DELTA: dict[str, int] = {"parent-child": -1, "spouse": 0, "sibling": 0}

# A conservative single generation: two birth/death years attributed to
# the same Person more than this far apart are more likely two different
# same-named people than a typo or Julian/Gregorian calendar drift.
CONFLICTING_YEAR_GAP_THRESHOLD = 18

# A child's birth and death records may be linked when the death falls
# inside this many years of the birth. The point is a record pair that
# describes one child (the common infant/short-childhood death the register
# corpus records separately), not an adult whose two records merely share a
# name -- an adult's death record is usually decades away from the birth and
# is left as its own identity for a human to merge.
MAX_CHILD_EVENT_LINK_YEARS = 18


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

_YEAR_RE = re.compile(r"(\d{3,4})")

logger = logging.getLogger(__name__)


def _extract_year(text: str | None) -> int | None:
    if not text:
        return None
    m = _YEAR_RE.search(text)
    return int(m.group(1)) if m else None


def _canonical_identity_suffix(value: str | None) -> str | None:
    """The identity index's one canonical form for an identity suffix.

    Suffixes reach get_or_create_person from several producers -- a raw
    birth-year string from extraction's same-sheet collision handling,
    the raw birth_year or birth_place resolve_identity_suffix falls back
    to, the "distinct-from-Pn" fallback -- which can state the same
    person's disambiguating data at different shapes: a full date vs the
    bare year, a noisy year, a place with case/punctuation noise.
    Indexing the raw string would mint one Person per stated shape for
    one real person.

    The comparison vocabulary is the machinery's own, not a new
    primitive: a year is compared through _extract_year (which reads one
    3-4 digit run out of any date text -- the same extraction the
    conflict checks use), and a place through normalize_place (which
    folds case/punctuation noise and the curated place groups). The
    suffix simply joins them: the stated year when the value contains
    one, the normalized place otherwise, so two mentions of the same
    person hash to the same index key no matter which shape their facts
    arrived in. No edit distance, ever (INV-02): canonicalization only
    ever merges suffixes whose underlying birth data was already equal
    under exactly these comparisons, and it is idempotent --
    canonicalizing twice yields the same string."""
    if value is None:
        return None
    year = _extract_year(value)
    if year is not None:
        return str(year)
    return normalize_place(value)


def _distinct_dated_death_events(
    new_death: str | None, existing_death: str | None,
) -> bool:
    """Do two sources state two different *years* for one death event?

    The P240/P249 split signal (R099, M050/S03): a death register names a
    person and a dated death event and little else, so when two such
    records for the same name give different death years they are two
    people -- not one person with a source error (the opposite of the
    M047/S03 policy for identities anchored by birth data, see
    ``resolve_identity_suffix``).

    Year-only on purpose, through ``_extract_year`` (the machinery's own
    extraction): a same-year day or month difference is one death event
    reported twice with a transcription discrepancy, and stays a
    note-level source disagreement (M006 plurality), never a split. A
    missing or unparseable side is not evidence of anything -- an
    identity with no death year yet simply merges the fact, exactly like
    ``_death_precedes_birth``."""
    new = _extract_year(new_death)
    existing = _extract_year(existing_death)
    if new is None or existing is None:
        return False
    return new != existing


def _death_precedes_birth(death_value: str | None, birth_value: str | None) -> bool:
    """Does one person's stated death year precede another's stated birth
    year? A death before a birth is physically impossible for one person,
    so two facts stating that combination are two different same-named
    people -- a split signal the birth-data-only conflict check alone
    cannot see (the birth data may sit inside the within-threshold gap).

    Strict: only fires when BOTH values parse to a year (via
    _extract_year, the machinery's own extraction) and death < birth.
    A missing or unparseable side is not evidence of anything, and an
    equal year never fires (same-year death/birth is ordinary source
    noise, not an impossibility)."""
    death = _extract_year(death_value)
    birth = _extract_year(birth_value)
    if death is None or birth is None:
        return False
    return death < birth


_CONFLICT_FIELD_LABELS = {
    "birth_year": "birth year",
    "death_year": "death year",
    "birth_place": "birth place",
    "death_place": "death place",
}


def _describe_conflict(field_name: str, existing: str, new: str) -> str | None:
    """A second, different value for a field that's already set usually
    just means one source had less detail than another (e.g. "1902" vs
    "20 Oct 1902") -- but sometimes it means this Person node is actually
    two different same-named people whose facts got merged. Returns a
    note describing the conflict when it looks like the latter, or None
    when it doesn't look worth flagging.

    Years: only flagged when they're further apart than a plausible
    typo/calendar-drift margin (CONFLICTING_YEAR_GAP_THRESHOLD) -- two
    close-but-different years are common source noise, not a merge
    signal. Places: flagged whenever they differ at all after
    normalization, since (unlike years) there's no natural "drift"
    between two genuinely-the-same place names, so any real difference
    is a more reliable signal here than for years. The two source
    families do have house styles for the same village ("Arzis" vs
    "Arcis"), which is why the comparison goes through normalize_place's
    curated groups rather than plain normalization."""
    label = _CONFLICT_FIELD_LABELS.get(field_name)
    if label is None:
        return None
    if field_name in ("birth_year", "death_year"):
        existing_year, new_year = _extract_year(existing), _extract_year(new)
        if existing_year is None or new_year is None:
            return None
        if abs(existing_year - new_year) <= CONFLICTING_YEAR_GAP_THRESHOLD:
            return None
    elif field_name in ("birth_place", "death_place"):
        if normalize_place(existing) == normalize_place(new):
            return None  # same place, different spelling/punctuation
    else:
        return None
    return (
        f"Possible distinct person merged: conflicting {label} {existing!r} vs {new!r} "
        "-- likely two different same-named people."
    )


def _fact_positively_agrees_with_variant(
    variant: Person, birth_year: str | None, birth_place: str | None,
) -> bool:
    """Does a fact's stated birth data positively agree with what this
    split-off variant of the same (given, surname) has recorded, judged
    by exactly the comparisons _describe_conflict uses?

    Two conditions, both from the machinery's own vocabulary (no new
    comparison, no edit distance, INV-02):

    - every pair of values the fact and the variant BOTH state must be
      conflict-free (a stated year pair within
      CONFLICTING_YEAR_GAP_THRESHOLD, a stated place pair
      normalize_place-equal) -- a stated pair that conflicts is a
      disagreement, not an agreement, and disqualifies the rejoin;
    - at least one stated pair must be EQUAL under the machinery's own
      comparison (the same extracted year, or the same normalized
      place), because the within-threshold tolerance alone cannot be
      the rejoin signal: two genuinely different same-named people born
      a few years apart sit inside that same tolerance too, and
      rejoining on tolerance alone would merge them -- exactly the
      over-merge
      test_identity_split_rejoin.test_multiple_agreeing_variants_stay_conservative
      pins. Equality is what distinguishes a repeat mention of the same
      person (a noisy year beside an unchanged place, or a fuller date
      carrying the same year) from a second person who merely falls
      inside the noise margin. A fact and a variant that share no
      stated pair never rejoin either: the rejoin is always backed by a
      real comparison between two stated values, never by missing data."""
    stated = False
    equal_pair = False
    for field_name, new_value, existing_value in (
        ("birth_year", birth_year, variant.birth_year),
        ("birth_place", birth_place, variant.birth_place),
    ):
        if new_value and existing_value:
            if _describe_conflict(field_name, existing_value, new_value):
                return False
            stated = True
            if field_name in ("birth_year", "death_year"):
                equal_pair = equal_pair or _extract_year(existing_value) == _extract_year(new_value)
            else:
                equal_pair = equal_pair or normalize_place(existing_value) == normalize_place(new_value)
    return stated and equal_pair

# Fields holding a date, where two values can differ in *precision*
# ("1902" vs "20 Oct 1902") rather than in substance.
_DATE_FIELDS = frozenset({"birth_year", "death_year"})

# Fields holding a place name, where two values can be one village under
# two house styles ("Neu Arzis" vs "Neu Arcis") rather than two villages.
_PLACE_FIELDS = frozenset({"birth_place", "death_place"})

# Fields holding death data. A death year/place is a single datapoint
# that sources disagree on constantly, so a death-only discrepancy on an
# identity whose name + birth data already agree is recorded as a
# disagreement for a human to verify, never as "likely two different
# same-named people" (M047/S03). Two death-data split signals remain in
# resolve_identity_suffix: the death-before-birth impossibility, and two
# distinct dated death events for a name whose only dated identity anchor
# IS the death event (R099, the P240/P249 shape).
_DEATH_FIELDS = frozenset({"death_year", "death_place"})


def _date_components_agree(a, b, components) -> bool:
    """Do two parsed dates agree everywhere they overlap? A component
    only one of them states is not a disagreement -- it is missing
    detail, which is the normal case across sources of different
    resolution."""
    return all(
        x is None or y is None or x == y
        for x, y in ((getattr(a, c), getattr(b, c)) for c in components)
    )


def _date_refines(existing: str, new: str) -> bool:
    """Is ``new`` the same date as ``existing``, only stated more
    precisely? Sources routinely carry one birth at different
    resolutions -- a parish register gives the full day, a compilation
    index gives the bare year -- and keeping whichever happened to
    arrive first discards real detail for no reason. A refinement
    agrees on every component both dates state, and states more of them."""
    a, b = parse_date(existing), parse_date(new)
    if a is None or b is None:
        return False

    def stated(d) -> int:
        return sum(c is not None for c in (d.year, d.month, d.day))

    if stated(b) <= stated(a):
        return False
    return _date_components_agree(a, b, ("year", "month", "day"))


def _date_disagreement_subject(
    field_name: str,
    existing: str,
    new: str,
    *,
    death_wording: bool = False,
) -> tuple[str, str | None]:
    """Choose the field label (and any differing-component detail) for a
    date-disagreement note.

    A year-only label is wrong when two sources state the same year and
    differ only on the day or month -- the reviewer is told to compare years
    while the real discrepancy is a number of days. The label therefore
    follows what actually differs:

    - different stated years -> ``"birth year"``
    - same year, differing month and/or day -> ``"birth date"`` naming the
      component(s) that differ
    - a value with no readable year -> ``"birth date"`` with ``"year
      unclear"`` as the detail

    Death data keeps its established ``"death year"`` wording (M047/S03):
    the death-year callers already established that the years are the thing
    that disagrees, and existing review output depends on that phrase.
    """
    stem = "death" if field_name.startswith("death") else "birth"
    if death_wording:
        return f"{stem} year", None
    a, b = parse_date(existing), parse_date(new)
    if a is None or b is None:
        return f"{stem} date", "year unclear"
    if a.year != b.year:
        return f"{stem} year", None
    differing = [
        name for name in ("month", "day") if getattr(a, name) != getattr(b, name)
    ]
    if not differing:
        return f"{stem} date", None
    if len(differing) == 1:
        return f"{stem} date", f"{differing[0]} differs"
    return f"{stem} date", "month and day differ"


def _describe_date_disagreement(
    field_name: str, existing: str, new: str, *, year_disagreement: bool = False,
) -> str | None:
    """Two sources giving genuinely different dates for one person --
    differing on the day or the month, not merely on how much detail
    they state.

    Deliberately kept apart from _describe_conflict. That function
    answers "are these two different people?", and its answer splits
    identities. A day-level difference must never do that: one woman
    recorded as born "1 Jan 1906" as a child on her father's family
    sheet and "18 Jan 1908" as the wife on her husband's is a
    transcription discrepancy between two sheets, not two women. This
    answers the far weaker question "should a human be told these
    disagree?", and only ever produces a note.

    The year alone deliberately does not fire this for birth data: two
    close-but-different years are ordinary source noise (see
    CONFLICTING_YEAR_GAP_THRESHOLD), and years far enough apart to mean
    something are already caught by _describe_conflict. ``year_disagreement``
    is the death-data callers' mode (M047/S03): there the caller has
    already established that a death-year conflict is beyond that
    noise margin, and the death-year disagreement deserves the same
    note-level treatment as a day/month difference rather than an
    identity split."""
    if _CONFLICT_FIELD_LABELS.get(field_name) is None:
        return None
    a, b = parse_date(existing), parse_date(new)
    if a is None or b is None:
        return None
    if year_disagreement:
        if a.year == b.year:
            return None
    elif _date_components_agree(a, b, ("month", "day")):
        return None
    label, detail = _date_disagreement_subject(
        field_name, existing, new, death_wording=field_name in _DEATH_FIELDS,
    )
    detail_clause = f" ({detail})" if detail else ""
    return (
        f"Sources disagree on {label}{detail_clause}: {existing!r} vs {new!r} "
        "-- keeping the first. Verify against the source documents."
    )


def _describe_death_disagreement(field_name: str, existing: str, new: str) -> str | None:
    """The note for a death-only discrepancy (M047/S03).

    Called only after _describe_conflict already judged this pair a
    conflict, i.e. a death year more than CONFLICTING_YEAR_GAP_THRESHOLD
    apart or a death place that differs after normalize_place. Neither is
    identity evidence: name and birth data are the identity anchors, and a
    death datapoint is exactly what a compiler is most likely to get wrong
    or attribute to the wrong person. The note therefore states the
    disagreement and asks for source verification instead of claiming two
    people were merged -- while resolve_identity_suffix keeps the
    death-before-birth impossibility and the two-distinct-dated-death-events
    split as the death-data split signals."""
    if field_name == "death_year":
        return _describe_date_disagreement(
            field_name, existing, new, year_disagreement=True,
        )
    if field_name == "death_place":
        label = _CONFLICT_FIELD_LABELS.get(field_name)
        if label is None or normalize_place(existing) == normalize_place(new):
            return None
        return (
            f"Sources disagree on {label}: {existing!r} vs {new!r} -- keeping the first. "
            "Verify against the source documents."
        )
    return None


def _place_merge_note(field_name: str, value: str) -> str | None:
    """The note for a place spelling the curated groups canonicalize.

    A place is STORED and exported under the first-listed spelling of its
    group (``canonical_place``), so a spelling that is NOT that canonical
    one was decided away from the source's wording -- the discarded
    spelling has to stay visible to the reviewer, the only one able to tell
    a group was wrong. A value that already IS the canonical spelling (or is
    not in any group) needs no note: reporting it would bury the merges
    that mean something.
    """
    label = _CONFLICT_FIELD_LABELS.get(field_name)
    if label is None:
        return None
    canonical = canonical_place(value)
    if normalize_name(value) == normalize_name(canonical):
        return None
    return (
        f"Place spellings merged: {label} {value!r} and {canonical!r} are one place per "
        "the curated place groups -- keeping the first."
    )


def _describe_place_merge(field_name: str, existing: str, new: str) -> str | None:
    """Two spellings the curated place groups say are one village.

    Only the first-listed spelling survives into the export; the discarded
    spelling stays visible to the reviewer (see :func:`_place_merge_note`).
    """
    if normalize_place(existing) != normalize_place(new):
        return None
    return _place_merge_note(field_name, new)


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
    two direction-dependent edges and fact_ids."""
    evidence = Evidence(
        document_url=candidate.document_url,
        search_name=subject.display_name(),
        category="",
        snippet_text=candidate.evidence_snippet,
        pattern_name=candidate.pattern_name,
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


class PersonGraph:
    def __init__(self) -> None:
        self.g = nx.MultiDiGraph()
        self._people: dict[str, Person] = {}
        self._identity_index: dict[tuple[str, str, str | None], str] = {}
        self._marriages: dict[frozenset[str], tuple[str | None, str | None]] = {}
        # Marriage provenance (R016/R031): per couple, the FactSource of
        # each marriage field that WON the merge -- recorded exactly when
        # the call's value is the one that survives, never for a losing
        # value, and only for fields the winning call actually supplied
        # provenance for (absent/None = honest gap, never fabricated).
        self._marriage_provenance: dict[frozenset[str], dict[str, FactSource]] = {}
        # A parent-child-only view, kept separate from self.g (which also
        # holds spouse/sibling edges that don't imply ancestry), so cycle
        # detection can run a plain reachability check on just descent.
        self._parent_child_graph = nx.DiGraph()
        # Signed generation offset from the crawl subject, for everyone
        # reachable from them: +1 per step towards a parent, -1 towards a
        # child, unchanged across a spouse/sibling edge. Absent means
        # "no relationship path back to the subject" -- an unrelated
        # same-named person, not generation 0.
        self._generation: dict[str, int] = {}
        self._generation_root: str | None = None
        self._next_id = 1
        # Per-person, per-field citation tallies for the plurality policy
        # (T04): person_id -> field_name -> value_string -> set of document_urls
        # that cited that value. Populated only for _DATE_FIELDS via
        # merge_person_attrs when fact_sources carries a document_url.
        self._date_tallies: dict[str, dict[str, dict[str, set[str]]]] = {}
        # D085 memoization contract: these two counters are the invalidation
        # signal for the lazy lineage reachability sets (_lineage_* below)
        # and, via identity_version, for SearchQueue's per-version resolve
        # memo (search_order.py). Every mutation that can change what
        # lineage() returns or what a (given, surname) pair resolves to
        # must bump the matching counter at its own mutation site. Audited
        # for D085: the node-creating (and _identity_index-writing) paths
        # are get_or_create_person's new-person path and the post-crawl
        # identity merge (_merge_identity, which removes the merged
        # identity's index keys and leaves its survivor one canonical
        # entry, bumping both counters), the only ordinary edge-adding path
        # is add_relationship (the post-crawl pass also moves edges through
        # that same method),
        # re-anchoring the generation root is set_generation_root
        # (topology -- the root anchors every classification), and an
        # _identity_index entry is otherwise written once at creation.
        # merge_person_attrs / record_marriage / the date tallies need no
        # bump: no topology, no index change, and person_identity_key is a
        # pure function of the raw name. Direct mutation of self.g /
        # _parent_child_graph / _identity_index outside the public methods
        # voids both memos silently.
        self._identity_version: int = 0
        self._topology_version: int = 0
        # lineage()'s per-version reachability sets, built lazily by
        # _rebuild_lineage_sets when _lineage_sets_version falls behind
        # _topology_version (two pcg traversals + one component walk per
        # topology bump, instead of two BFS + a non-view to_undirected()
        # deepcopy per call). Untouched by identity bumps: a new Person
        # starts unconnected, so membership of existing nodes cannot change
        # until an edge is added.
        self._lineage_sets_version: int | None = None
        self._lineage_ancestors: set[str] = set()
        self._lineage_descendants: set[str] = set()
        self._lineage_component: set[str] = set()
        # M027/S01 phase-1: the direct-ancestor person ids the crawl actually
        # searched during the ancestors-first ancestor climb (oldest-first).
        # Populated by crawl.run_crawl when strategy == "ancestors-first";
        # phase 2 (S02) re-anchors on the oldest members of this set.  Empty
        # under direct-first/bfs (phase 1 is not performed).
        self.direct_ancestors: set[str] = set()
        # M027/S02 phase-2: the ancestor-anchored downward sweep state.
        # ``_phase2_active`` flips true once ``activate_phase2`` has run
        # (only under ancestors-first, after the phase-1 climb drains);
        # ``_phase2_descendants`` is the descendant scope -- everyone
        # reachable downward from any direct ancestor via parent-child
        # edges -- and grows as the sweep discovers deeper descendants.
        # Empty and inactive under direct-first/bfs (phase 2 is not
        # performed), so their enqueue gates stay byte-identical.
        self._phase2_active: bool = False
        self._phase2_descendants: set[str] = set()

    @property
    def identity_version(self) -> int:
        """Bumped whenever a new Person is created (the only
        _identity_index mutation); the per-version key SearchQueue's resolve
        memo invalidates on (D085). Read-only -- the bump sites live on the
        mutation paths themselves."""
        return self._identity_version

    @property
    def topology_version(self) -> int:
        """Bumped by every graph-topology change (relationship edge or a
        re-anchored generation root); the version the lineage reachability
        sets are keyed on (D085). Read-only."""
        return self._topology_version

    def parent_child_view(self) -> nx.DiGraph:
        """The parent-child-only view (parent -> child), as a live graph.

        Read-only: callers must treat it as a view and never mutate it.
        Exposed so kinship.py can walk descent without reaching into the
        private attribute from another module (and without copying the
        graph per call). Every mutation goes through add_relationship /
        split paths, which keep this view in lockstep with the topology
        counter."""
        return self._parent_child_graph
    def person_stable_id(self, person: Person) -> str:
        """The path-independent content id for one person (M048/S04, D150).

        ``P<n>`` is the in-run handle (discovery/arrival order, renumbered
        on every re-crawl); this id is derived only from the person's
        exported content -- name key plus canonicalized birth/death data
        -- so a re-crawl that renumbers ``P<n>`` still resolves the same
        person. It is intentionally computed on demand from the person's
        *final* fields rather than cached at ``_new_id`` time: birth/death
        data arrives later through :meth:`merge_person_attrs`, and an id
        minted at creation would bind to an empty suffix.

        The canonicalization is :mod:`odessa_tool.person_identity`'s
        contract (its copy of ``_canonical_identity_suffix`` is pinned
        against this module's helper by the S03 property test). Any
        change to the canonical parts -- name key or the four
        disambiguating data fields -- must bump
        ``person_identity._IDENTITY_PAYLOAD_VERSION``; otherwise every
        previously minted cross-crawl binding silently points at a
        different person.
        """
        return person_identity.stable_person_id(
            person.primary_given,
            person.primary_surname,
            birth_year=person.birth_year,
            birth_place=person.birth_place,
            death_year=person.death_year,
            death_place=person.death_place,
        )

    def _new_id(self) -> str:
        pid = f"P{self._next_id}"
        self._next_id += 1
        return pid

    def get_or_create_person(
        self, given: str, surname: str, variant_table: VariantTable, depth: int,
        identity_suffix: str | None = None,
    ) -> Person:
        # ODESSA source text sometimes writes a name in ALL CAPS for
        # emphasis (e.g. a surname in narrative prose); undo that here,
        # at the single choke point every given/surname pair passes
        # through, so every downstream export sees ordinary title case.
        # Identity matching is unaffected -- person_identity_key already
        # normalizes case on its own.
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        # identity_suffix (typically a birth year) is folded into the
        # dedup key only when the caller explicitly supplies one -- e.g.
        # a child named after their own parent/grandparent within one
        # family sheet, or a split-off repeat mention -- to keep the two
        # apart. It never appears in any displayed/exported name, only
        # here as an index disambiguator. The suffix is canonicalized
        # first (_canonical_identity_suffix): suffixes arrive from
        # several producers stating the same person's disambiguating
        # birth data at different shapes (a full date vs the bare year,
        # a place with punctuation noise), and indexing the raw string
        # would mint one Person per stated shape for one real person.
        index_key = (key.given, key.surname, _canonical_identity_suffix(identity_suffix))

        # D-08 / INV-02: a key missing either name part is non-matchable.
        # Never read from or write to _identity_index for such a key; two
        # rows that share only a surname (or only a given name) must always
        # create separate nodes, never collapse into one Person.
        if key.is_matchable:
            existing_id = self._identity_index.get(index_key)
            if existing_id:
                person = self._people[existing_id]
                person.given_names.add(given)
                person.surnames.add(surname)
                person.depth_discovered = min(person.depth_discovered, depth)
                return person

        person = Person(
            id=self._new_id(),
            primary_given=given,
            primary_surname=surname,
            given_names={given},
            surnames={surname},
            depth_discovered=depth,
        )
        if identity_suffix:
            person.notes.append(
                "Identity kept distinct from another same-named person (disambiguated by birth/"
                "death data or register parent columns) -- verify this split is correct."
            )
        self._people[person.id] = person
        if key.is_matchable:
            self._identity_index[index_key] = person.id
        self.g.add_node(person.id)
        # D085: bumped at the END of the new-person path -- the only
        # _identity_index write in the codebase (and only when matchable,
        # but a non-matchable new node is bumped too: one simple bump
        # point on the one node-creation path; the wasted resolve-memo
        # clear costs one O(distinct pending names) rebuild and can never
        # produce a wrong answer). The existing-person return above never
        # bumps: it only widens given_names/surnames and lowers
        # depth_discovered, none of which change resolution.
        self._identity_version += 1
        return person

    def resolve_identity_suffix(
        self, given: str, surname: str, variant_table: VariantTable,
        birth_year: str | None, birth_place: str | None,
        death_year: str | None = None, death_place: str | None = None,
    ) -> str | None:
        """Would merging a fact with this birth_year/birth_place into the
        *existing* default (unsuffixed) person under (given, surname)
        create the same kind of conflict merge_person_attrs would flag
        with a note? If so, return an identity suffix for the caller to
        pass to get_or_create_person instead -- routing this fact, and
        any relationship built from the same document, to a distinct Person
        rather than silently blending two different same-named people
        across unrelated source documents (a note alone doesn't stop
        their families' relationships from merging into one node).

        The returned suffix is always canonical
        (_canonical_identity_suffix), so repeat mentions of the same
        split-off person hash to the same index key however their birth
        data happens to be stated -- the full date "22 Sep 1899" and the
        bare year "1899", or a place stated with case/punctuation noise,
        are one split identity, not one node per stated shape.

        Before minting a Woltbrook-new suffix on the conflict path, the
        split-off variants already recorded under this (given, surname)
        are consulted with the machinery's own predicates
        (_fact_positively_agrees_with_variant -- no new comparison, no
        edit distance, INV-02): a variant positively agrees when every
        stated pair is conflict-free and at least one stated pair is
        EQUAL under the machinery's own comparison (same extracted year,
        or same normalized place) -- the within-threshold tolerance
        alone never routes a rejoin, because a genuinely different
        second person sits inside it too. Exactly one variant
        positively agreeing with the fact's stated data means this fact
        is a repeat mention of that same person: it rejoins that
        variant's identity (logged at INFO as [identity-rejoined])
        instead of minting a fragment node. With zero, or two or more,
        agreeing variants the engine keeps minting a new identity -- a
        conservative duplicate a human merges in Gramps is the lesser
        evil (INV-02's own rationale); a silent pick between two real
        people is not. The same consultation runs when no default
        identity exists at all (extraction's same-sheet collision
        suffixes can leave a name with split-off variants only): exactly
        one agreeing variant rejoins it -- otherwise the fact would
        mint a fresh competing default node for a person who already
        exists -- and anything else keeps the current behaviour. When
        the default identity exists and the fact does NOT conflict with
        it, no variant consultation happens at all: the fact routes to
        the default identity exactly as before, because without a
        conflict there is no signal that it belongs to anyone else
        (this residual stays conservative and is deliberately recorded
        as open work in docs/open_tasks.md).

        Death data splits on exactly two signals. Death-before-birth is
        physically impossible for one person (M032). Two distinct dated
        death events -- different years, when neither identity states a
        birth year -- are two people, the P240/P249 shape (R099,
        M050/S03): a death register is the identity's only dated anchor,
        so a second death record for the same name at a different year
        cannot be the same person with a source error. A same-year
        day/month difference is one event reported twice and stays a
        note-level disagreement. When either identity is birth-anchored
        the M047/S03 policy still applies: name + birth data already
        agree, so a death datapoint disagreement is a reviewable note,
        never a split."""
        if not birth_year and not birth_place and not death_year and not death_place:
            return None
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        existing_id = self._identity_index.get((key.given, key.surname, None))
        if existing_id is None:
            # No default identity under this name -- e.g. a name that
            # only ever appeared inside a same-sheet collision, which
            # carries its own suffix. Without a default to conflict
            # against, exactly one positively agreeing variant is the
            # only thing that stops this fact minting a fresh competing
            # default node for a person who already exists. (This is a
            # split decision, so scanning the identity index here is
            # acceptable -- see the comment on _split_off_variants.)
            agreeing = [
                (suffix, person)
                for suffix, person in self._split_off_variants(key.given, key.surname)
                if _fact_positively_agrees_with_variant(person, birth_year, birth_place)
            ]
            if len(agreeing) == 1:
                return self._log_identity_rejoined(agreeing[0])
            return None
        existing = self._people[existing_id]
        # Death-before-birth is the physical-impossibility split signal: a
        # fact whose stated death year precedes the default's birth year (or
        # whose birth year postdates the default's recorded death) is
        # impossible for one person, so they are two different same-named
        # people -- the fused-spouse defect's signal, invisible to the
        # birth-data-only check when the infant's own birth year sits inside
        # CONFLICTING_YEAR_GAP_THRESHOLD of the adult's.
        #
        # Two distinct dated death events are the second death split signal
        # (R099, the P240/P249 shape): two death records for the same name
        # years apart are two people, not one with a source error. This is
        # deliberately NARROWER than "any death-year disagreement": it fires
        # only when NEITHER side states a birth year, i.e. the death event is
        # the only dated identity anchor either identity has. A birth-anchored
        # identity keeps the M047/S03 policy -- its name + birth data already
        # agree with the other document, so a death-datapoint disagreement
        # stays a reviewable note. See
        # tests/test_identity_death_only_split.py (birth-anchored, note only)
        # and tests/test_identity_death_event_split.py (death-event-anchored,
        # split), plus tests/test_review_replay.py's Heinrich fixture.
        birth_agrees_with_default = _fact_positively_agrees_with_variant(
            existing, birth_year, birth_place,
        )
        death_event_split = (
            birth_year is None
            and existing.birth_year is None
            and _distinct_dated_death_events(death_year, existing.death_year)
        )
        conflicts_with_default = (
            (
                not birth_agrees_with_default
                and (
                    _death_precedes_birth(death_year, existing.birth_year)
                    or _death_precedes_birth(existing.death_year, birth_year)
                )
            )
            or death_event_split
            or any(
                new_value and existing_value
                and _describe_conflict(field_name, existing_value, new_value)
                for field_name, new_value, existing_value in (
                    ("birth_year", birth_year, existing.birth_year),
                    ("birth_place", birth_place, existing.birth_place),
                )
            )
        )
        if not conflicts_with_default:
            # The fact belongs to the default identity exactly as before.
            # Deliberately no variant preference here: without a conflict
            # there is no signal this fact is anything but the default
            # person (see tests/test_identity_split_rejoin.py's guards).
            # This is the hot path (an ordinary repeat mention), so it
            # must not pay for the variant scan below.
            return None
        # Split-off variants under this name. Scanning the identity index
        # is acceptable here: this only runs once a conflict against the
        # default made a split decision necessary -- the ordinary dedup
        # path never reaches it.
        agreeing = [
            (suffix, person)
            for suffix, person in self._split_off_variants(key.given, key.surname)
            if _fact_positively_agrees_with_variant(person, birth_year, birth_place)
        ]
        if len(agreeing) == 1:
            return self._log_identity_rejoined(agreeing[0])
        return _canonical_identity_suffix(birth_year or birth_place or death_year or death_place)

    def _split_off_variants(self, given_key: str, surname_key: str) -> list[tuple[str, Person]]:
        """The (canonical suffix, person) pairs of every split-off identity
        already recorded under this canonical (given, surname) -- a scan
        of the identity index, acceptable because only a split decision
        (a conflict with the default, or no default at all) consults it."""
        return [
            (suffix, self._people[person_id])
            for (v_given, v_surname, suffix), person_id in self._identity_index.items()
            if v_given == given_key and v_surname == surname_key and suffix is not None
        ]

    def identity_variants(
        self, given: str, surname: str, variant_table: VariantTable,
    ) -> tuple[Person, ...]:
        """The split-off identities already recorded under this canonical
        (given, surname), the default identity excluded. Read-only.

        Exposed for the crawl's endpoint-identity decision (M050/S03): a
        candidate that states neither birth data nor an explicit identity
        suffix can only be routed to the default identity, and when this
        returns anything the default is a guess between real people -- the
        edge must be withheld rather than attached to whichever node the
        name happened to create first (INV-02: a withheld edge, never a
        wrong one).

        The identity index scan is acceptable for the same reason
        ``_split_off_variants`` documents: this only runs on the
        identity-less branch, never the ordinary dedup path."""
        key = person_identity_key(
            normalize_display_casing(given), normalize_display_casing(surname), variant_table,
        )
        return tuple(
            person for _suffix, person in self._split_off_variants(key.given, key.surname)
        )

    def _recorded_parents(self, person_id: str) -> frozenset[str]:
        """The parents currently recorded for one person, or the empty set
        when the person is not a node of the parent-child graph.

        ``_parent_child_graph`` only gains a node when a parent-child edge
        touches it. A split-off identity is added to ``_people`` (and the
        identity index) before its first parent-child edge exists, so
        asking the graph directly can raise NetworkXError for a perfectly
        valid Person. Absence of a node means absence of recorded parents,
        not an unknown person -- exactly the reading the callers need."""
        if not self._parent_child_graph.has_node(person_id):
            return frozenset()
        return frozenset(self._parent_child_graph.predecessors(person_id))

    def _is_split_identity(self, person_id: str) -> bool:
        """Is this Person an indexed split-off identity (its key carries a
        canonical suffix), rather than the default identity for its name?

        Used by merge_person_attrs' C1 guard (M042/S05): a person kept
        distinct because a record's own birth data contradicted the default
        must keep the place that split established, never have it replaced by
        a later document's conflicting value. The scan is acceptable here
        because it only runs on a place-field conflict (the rare path, never
        the ordinary merge). Deliberately does not count the
        split_fused_spouses/post-crawl clusters, which are not indexed under a
        suffix (they have no canonical identity key)."""
        return any(
            pid == person_id and suffix is not None
            for (_given, _surname, suffix), pid in self._identity_index.items()
        )

    def _log_identity_rejoined(self, agreed: tuple[str, Person]) -> str:
        """Emit the [identity-rejoined] INFO line and return the agreed
        variant's canonical suffix (already the index's stored form), so
        both rejoin paths share one log format."""
        suffix, person = agreed
        logger.info(
            "[identity-rejoined] %s (split-off identity suffix %r): repeat birth fact "
            "rejoins the existing person instead of minting a new identity",
            person.display_name(), suffix,
        )
        return suffix

    def resolve_child_identity_suffix_for_parent_conflict(
        self, given: str, surname: str, variant_table: VariantTable,
        parent_id: str, birth_year: str | None, birth_place: str | None,
        parent_pair_ids: tuple[str, ...] | None = None,
    ) -> str | None:
        """A child-specific companion to resolve_identity_suffix, catching
        a case that check alone misses: two different children sharing a
        name (e.g. cousins both named after the same grandparent) whose
        birth years happen to fall within CONFLICTING_YEAR_GAP_THRESHOLD
        of each other -- close enough that the birth-year/place check
        alone treats them as the same person and merges them, even though
        the *existing* default (given, surname) identity already has
        MAX_PARENTS_PER_CHILD recorded parents, neither of which is
        parent_id.

        Real-world bug found reviewing Gramps imports: Gottlieb Rehberg
        and Lydia Kessler's daughter Adele (b. 15 Oct 1932) absorbed
        Bernhard Rehberg and Rosina Fischer's unrelated daughter, also
        named Adele Rehberg (b. 24 Sep 1934) -- a 2-year gap, well
        under the typo/calendar-drift tolerance -- so Bernhard's Adele
        was silently discarded rather than split off, with no note (the
        gap wasn't wide enough for merge_person_attrs to flag it either).

        Deliberately requires this fact's own birth_year/birth_place to
        actually *differ* from what's already recorded (no gap tolerance
        -- any difference counts), not merely that a 3rd distinct parent
        showed up: when the two facts' vital data agree (or neither has
        any), a 3rd distinct parent is ambiguous on its own -- it may
        still be the same child compiled from two overlapping records --
        and the existing would_exceed_max_parents rejection already
        handles that case correctly by leaving the extra parent unlinked
        without splitting the identity (see
        test_crawl_structural.test_run_crawl_rejects_a_third_distinct_parent,
        which deliberately keeps both sheets' Otto identical for this
        reason). It's only once the vital data itself disagrees that a
        3rd distinct parent becomes real evidence of a different person,
        which is what this method adds on top of would_exceed_max_parents
        (itself reused here, since "a 3rd distinct parent is essentially
        always a name collision" is exactly the judgment already made at
        that check -- this just applies it at identity-resolution time
        instead of after the wrong merge already happened and
        relationships built from this document were left with nothing to
        attach to).

        M042/S04 adds the record's own parent PAIR as a second, equally
        non-heuristic signal (``parent_pair_ids``: the distinct parent ids
        the fact's own sheet/row states for this child). When that pair is
        provably different from the parents already recorded on the default
        identity (every id is a resolved, distinct Person), the fact is a
        different family's statement about this name -- the pair itself is
        the evidence, exactly as a register's Father/Mother columns already
        split same-named rows (registers._parent_pair_suffix). A pair that
        is merely incomplete (one resolvable parent) is never a pair and
        keeps the old rejection (absence of evidence). When both signals
        are absent the method returns None, so the caller keeps today's
        would_exceed_max_parents rejection unchanged (no guessing).

        The split is bounded to one identity per (name, parent pair): an
        already-minted split-off identity whose recorded parent set equals
        the fact's pair is preferred and its suffix returned, otherwise the
        suffix is keyed on the parents' canonical names (canonicalized by
        get_or_create_person), so repeat mentions rejoin it and no recursive
        split can occur."""
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        existing_id = self._identity_index.get((key.given, key.surname, None))
        if existing_id is None:
            return None
        if not self.would_exceed_max_parents(existing_id, parent_id):
            return None
        existing = self._people[existing_id]
        existing_year, new_year = _extract_year(existing.birth_year), _extract_year(birth_year)
        year_differs = existing_year is not None and new_year is not None and existing_year != new_year
        existing_place = normalize_place(existing.birth_place) if existing.birth_place else None
        new_place = normalize_place(birth_place) if birth_place else None
        place_differs = existing_place is not None and new_place is not None and existing_place != new_place

        fact_pair = frozenset(parent_pair_ids or ())
        pair_differs = False
        if len(fact_pair) >= MAX_PARENTS_PER_CHILD:
            recorded = self._recorded_parents(existing_id)
            pair_differs = fact_pair != recorded

        if not (year_differs or place_differs or pair_differs):
            return None
        if pair_differs:
            # Bound the split to one identity per (name, parent pair): an
            # existing split-off identity already carrying exactly this
            # pair is the same child mentioned again, not a new one.
            for suffix, person in self._split_off_variants(key.given, key.surname):
                recorded_pair = self._recorded_parents(person.id)
                if recorded_pair == fact_pair:
                    return suffix
            # Key the suffix on the parents' canonical NAMES (the registers'
            # "register-parents ..." vocabulary), not their numeric ids:
            # _canonical_identity_suffix reads a 3-4 digit run as a birth
            # year, so "parents-P100-P101" would canonicalize to "100" and
            # collide with another pair once ids reach three digits.
            pair_names = sorted(
                normalize_name(
                    f"{self._people[pid].primary_given} {self._people[pid].primary_surname}"
                )
                for pid in fact_pair
            )
            return "parents-" + "-".join(pair_names)
        return birth_year or birth_place or f"distinct-from-{existing_id}"

    def resolve_parent_identity_suffix_for_co_parent(
        self, given: str, surname: str, variant_table: VariantTable,
        co_parent_id: str,
    ) -> str | None:
        """The parent-side companion to the child split (M042/S04, D1).

        A family sheet can name a parent with nothing but a bare name
        while the record's own other parent row is fully resolved. When
        the bare name's default identity is chronologically impossible as
        the child's parent (e.g. it died before the child was born) and
        exactly one OTHER same-named identity is already recorded as the
        co-parent's spouse, that other identity is the one the record's
        own parent PAIR names -- return its suffix so the caller can
        re-attempt the edge on it instead of rejecting the right parent
        for the wrong node's data.

        Deliberately conservative (INV-02): only a split-off identity
        already linked to the co-parent is a candidate; zero candidates
        (nothing proves another person), two or more (ambiguous), or the
        default itself already being the co-parent's spouse all return
        None, which leaves today's rejection untouched. No name
        heuristics, no edit distance -- the record's stated couple is the
        whole signal."""
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        default_id = self._identity_index.get((key.given, key.surname, None))
        if default_id is None or default_id == co_parent_id:
            return None
        co_spouses = set(self.spouses_of(co_parent_id))
        if default_id in co_spouses:
            return None  # the default already is the record's pair
        candidates = [
            (suffix, person)
            for suffix, person in self._split_off_variants(key.given, key.surname)
            if person.id in co_spouses and person.id != co_parent_id
        ]
        if len(candidates) != 1:
            return None
        return candidates[0][0]

    def resolve_sibling_identity_suffix_for_parent_collision(
        self, given: str, surname: str, variant_table: VariantTable,
        other_id: str, current_id: str,
    ) -> str | None:
        """Resolve a sibling-side same-name collision (M042/S04, D2).

        The caller has a stated SIBLING fact between ``other_id`` and a
        person the sibling side resolved to (``current_id``), but the two
        are already recorded as parent-child -- the bare sibling name
        collapsed onto the parent instead of onto this family's child.
        The record itself states the sibling pair, and the pcf loop has
        already minted (or can find) the distinct same-named child; this
        method returns that child's suffix.

        A candidate must be a same-named identity other than
        ``current_id``/``other_id`` that shares at least one recorded
        parent with ``other_id`` -- the parent-pair data, not a guess,
        supports it being the stated sibling. Exactly one candidate
        returns its suffix; zero or several return None, leaving the
        caller's existing rejection path untouched (INV-02/INV-03)."""
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            return None
        pcg = self._parent_child_graph
        other_parents = set(pcg.predecessors(other_id)) if pcg.has_node(other_id) else set()
        if not other_parents:
            return None
        candidates: list[tuple[str, Person]] = []
        for suffix, person in self._split_off_variants(key.given, key.surname):
            if person.id in (current_id, other_id):
                continue
            person_parents = set(pcg.predecessors(person.id)) if pcg.has_node(person.id) else set()
            if not (person_parents & other_parents):
                continue
            candidates.append((suffix, person))
        if len(candidates) != 1:
            return None
        return candidates[0][0]

    def withhold_relationship(
        self, person_a_id: str, person_b_id: str, rel_type: str, note: str,
    ) -> int:
        """Withhold every recorded edge of ``rel_type`` between these two
        people, in either direction (M042/S04). INV-03 shape: the edge is
        rejected, both Person nodes stay, and both get the explanatory
        note -- used when birth data arrives AFTER an edge was recorded and
        makes it impossible (a parent younger than the plausible minimum
        at the child's birth). Returns the number of edges removed.

        Only the graph's own mutation paths are touched: the parent-child
        index edge is removed alongside the relationship edge, the
        topology version is bumped (D085) because a pcg edge changed, and
        the phase-2 descendant set is not rebuilt (it only ever grows as
        the sweep discovers people; a withheld edge is still reviewable in
        the review index). No identity index entry is touched."""
        removed = 0
        for a, b in ((person_a_id, person_b_id), (person_b_id, person_a_id)):
            for key, data in list(self.g.get_edge_data(a, b, default={}).items()):
                if data["rel"].type != rel_type:
                    continue
                self.g.remove_edge(a, b, key=key)
                removed += 1
        if removed and rel_type == "parent-child":
            for a, b in ((person_a_id, person_b_id), (person_b_id, person_a_id)):
                if self._parent_child_graph.has_edge(a, b):
                    self._parent_child_graph.remove_edge(a, b)
        if removed:
            self._topology_version += 1
            for person_id in (person_a_id, person_b_id):
                person = self._people.get(person_id)
                if person is not None and note not in person.notes:
                    person.notes.append(note)
        return removed

    def resolve_degenerate_same_name_child_suffix(
        self, parent_id: str, given: str, surname: str, variant_table: VariantTable,
    ) -> str | None:
        """The degenerate same-name parent-child split's suffix (T02).

        The caller has already established one of the record's own
        parent-child facts collapsed: both its sides resolved to the same
        Person node (crawl.py's pcf loop), or the fact side resolved to
        the same default node the parent side resolved to (crawl.py's
        person_facts loop). A person cannot be their own parent, so the
        collapse is NOT discardable noise -- it is the record's positive
        structural statement that two distinct people are in play: a
        same-named child (typically an infant whose row carries only its
        death data) and the adult it was named after. This method answers
        the only question the caller still needs answered: is the collapse
        actually a same-name one (this identity's canonical key equals the
        child names' canonical key under person_identity_key -- the same
        resolution every identity decision uses)? When it is, return the
        machinery's existing "distinct-from-{id}" vocabulary so the child
        side re-resolves onto its own identity; when it is not, return
        None and the caller keeps the old skip.

        No data predicates, no chronology, no new comparison vocabulary --
        the name equality plus the caller's established same-node collapse
        is the whole signal (INV-02: a stated structural fact, not a
        heuristic). Non-matchable keys (D-08: a missing name part can
        never be identity-matched) return None for the same reason they
        are never read from or written to the identity index.

        Like resolve_identity_suffix's returns, the suffix goes through
        _canonical_identity_suffix at get_or_create_person, so repeat
        mentions of the split child hash back to this one identity for as
        long as the graph lives -- while remaining deliberately
        non-canonical across documents (MEM119: the documented over-split
        trade; the review surface and a human merge in Gramps are the
        remedy)."""
        parent = self._people.get(parent_id)
        if parent is None:
            return None
        parent_key = person_identity_key(
            parent.primary_given, parent.primary_surname, variant_table,
        )
        child_key = person_identity_key(given, surname, variant_table)
        if not (parent_key.is_matchable and child_key.is_matchable):
            return None
        if (parent_key.given, parent_key.surname) != (child_key.given, child_key.surname):
            return None
        return f"distinct-from-{parent_id}"

    def subject_visit_conflict(
        self, person_id: str, birth_year: str | None, birth_place: str | None,
    ) -> str | None:
        """Does this birth_year/birth_place -- pulled from a document's own
        account of *this specific person_id* (e.g. their own row on a
        family group sheet) -- conflict with what's already recorded for
        them?

        Used right after extraction, before any relationships from that
        document are attached: the BFS queue only ever stores (given,
        surname, depth) with no identity_suffix, so a person who was
        already split into multiple same-named identities resolves back
        to whichever node happens to be the default one when popped as
        the crawl subject -- not necessarily the one this particular
        document is actually about. A conflict here is the signal that
        this document is very likely about a different same-named
        individual, and relationships built from it should not be
        attached to person_id."""
        person = self._people[person_id]
        for field_name, new_value, existing_value in (
            ("birth_year", birth_year, person.birth_year),
            ("birth_place", birth_place, person.birth_place),
        ):
            if new_value and existing_value:
                conflict = _describe_conflict(field_name, existing_value, new_value)
                if conflict:
                    return conflict
        return None

    def _add_date_tally(
        self, person_id: str, field_name: str, value: str, url: str | None
    ) -> None:
        if url is None:
            return
        (
            self._date_tallies
            .setdefault(person_id, {})
            .setdefault(field_name, {})
            .setdefault(value, set())
            .add(url)
        )

    def _date_tally_count(self, person_id: str, field_name: str, value: str) -> int:
        count = len(
            self._date_tallies.get(person_id, {}).get(field_name, {}).get(value, set())
        )
        return max(1, count)

    def _format_date_disagreement_note(
        self,
        field_name: str,
        existing: str,
        new_value: str,
        values_str: str,
        verdict: str,
    ) -> str:
        """Render a plurality-policy date note whose label matches what
        actually disagrees (M050/S05).

        The tally text (``values_str``) and the keeping/swapped verdict are
        unchanged from the reviewed M006/D075 policy; only the field label and
        the leading phrase follow the day/month/year split. ``year unclear``
        is stated as its own sentence because it is a data gap, not a
        component difference.
        """
        label, detail = _date_disagreement_subject(
            field_name, existing, new_value, death_wording=field_name in _DEATH_FIELDS,
        )
        detail_clause = f" ({detail})" if detail and detail != "year unclear" else ""
        unclear_sentence = " Year unclear." if detail == "year unclear" else ""
        return (
            f"Sources disagree on {label}{detail_clause}: {values_str} -- "
            f"{verdict}.{unclear_sentence} Verify against the source documents."
        )

    def _apply_date_plurality(
        self,
        person: "Person",
        person_id: str,
        field_name: str,
        existing: str,
        new_value: str,
        new_source: "FactSource | None",
    ) -> str | None:
        """Plurality citation policy for a day/month disagreement or within-
        threshold year difference that does not trigger an identity split.

        Two tiers, both inside the existing tally machinery:

        - Same stated year (or a shape from which no year can be read):
          per-value citation counts exactly as the M006 policy defined
          them -- raw value strings, the anonymous-1 floor on the count,
          and the reviewed note that names no documents. This tier owns
          day/month disagreements between two shapes of one year.
        - Differing stated years (D075): a corroboration vote keyed by
          the machinery's own _extract_year -- every value ever cited
          for the field groups by the year it states, each year's vote
          is the number of distinct document_urls that stated it in any
          shape (same anonymous-1 floor per value), and a challenger
          year with strictly more sources than the incumbent year's
          swaps in the tipper's value and citation (R016 winner-record
          rule, unchanged). This is the year dimension of the same
          plurality idea: two documents stating one year at two shapes
          ("18 Jan 1908" and bare "1908") corroborate that year, so a
          first-stated outlier year ("1906") cannot keep the field just
          because the shapes never tallied together.

        Ties keep the incumbent in both tiers (no oscillation). Returns
        the replacement note (always non-None when field_name is a date
        label), listing every cited value: the same-year tier with its
        source count and verdict exactly as reviewed (M006, byte-for-
        byte, no document names); the year-vote tier additionally names
        every citing document URL and the winning year's corroboration,
        so the agreeing source cluster a reviewer must judge (including
        a unanimous-but-wrong one) is visible in the note. The
        'Sources disagree on {label}: ' prefix is kept intact so
        review_replay.parse_warning_note continues to recognise it."""
        label = _CONFLICT_FIELD_LABELS.get(field_name)
        if label is None:
            return None
        challenger_url = new_source.document_url if new_source else None
        self._add_date_tally(person_id, field_name, new_value, challenger_url)

        incumbent_year = _extract_year(existing)
        challenger_year = _extract_year(new_value)

        def _unit(n: int) -> str:
            return "source" if n == 1 else "sources"

        if (
            incumbent_year is None
            or challenger_year is None
            or incumbent_year == challenger_year
        ):
            # Tier 1 -- per-value plurality, byte-for-byte the reviewed M006
            # policy: raw value strings, anonymous-1 floor, no document names.
            incumbent_count = self._date_tally_count(person_id, field_name, existing)
            challenger_count = self._date_tally_count(person_id, field_name, new_value)
            field_tallies = self._date_tallies.get(person_id, {}).get(field_name, {})
            all_values: set[str] = set(field_tallies.keys()) | {existing, new_value}

            def _fmt(v: str) -> str:
                n = self._date_tally_count(person_id, field_name, v)
                return f"{v!r} ({n} {_unit(n)})"

            sorted_vals = sorted(
                all_values,
                key=lambda v: (-self._date_tally_count(person_id, field_name, v), v),
            )
            values_str = ", ".join(_fmt(v) for v in sorted_vals)

            if challenger_count > incumbent_count:
                setattr(person, field_name, new_value)
                if new_source is not None:
                    person.fact_provenance[field_name] = new_source
                verdict = f"swapped to plurality value {new_value!r}"
            elif incumbent_count > 1:
                verdict = "keeping the plurality value"
            else:
                verdict = "keeping the first"

            return self._format_date_disagreement_note(
                field_name, existing, new_value, values_str, verdict,
            )

        # Tier 2 -- differing stated years (D075): the corroboration vote.
        # Votes come off the existing value -> set(url) tallies, grouped by
        # the year each value states (plus the current incumbent and this
        # challenger, which may not be tally keys when no FactSource ever
        # carried a URL for them); each year's vote is the max(1, len(urls))
        # anonymous-1 floor _date_tally_count already applies.
        tallied = self._date_tallies.get(person_id, {}).get(field_name, {})
        stated_values = list(tallied.keys())
        for v in (existing, new_value):
            if v not in stated_values:
                stated_values.append(v)
        year_group_urls: dict[int, set[str]] = {}
        for v in stated_values:
            year_group_urls.setdefault(_extract_year(v), set()).update(tallied.get(v, ()))

        def _year_votes(v: str) -> int:
            return max(1, len(year_group_urls.get(_extract_year(v), ())))

        incumbent_votes = _year_votes(existing)
        challenger_votes = _year_votes(new_value)

        def _fmt(v: str) -> str:
            n = self._date_tally_count(person_id, field_name, v)
            entry = f"{v!r} ({n} {_unit(n)}"
            urls = sorted(tallied.get(v, ()))
            if urls:
                entry += ": " + ", ".join(urls)
            return entry + ")"

        def _year_rank(v: str) -> tuple[int, int]:
            year = _extract_year(v)
            # Most-corroborated year first; ties read chronologically;
            # a value with no readable year (a bystander) sorts last.
            return (1, year) if year is not None else (2, 0)

        sorted_vals = sorted(
            stated_values,
            key=lambda v: (
                -_year_votes(v),
                _year_rank(v),
                -self._date_tally_count(person_id, field_name, v),
                v,
            ),
        )
        values_str = ", ".join(_fmt(v) for v in sorted_vals)

        if challenger_votes > incumbent_votes:
            setattr(person, field_name, new_value)
            if new_source is not None:
                person.fact_provenance[field_name] = new_source
            verdict = (
                f"swapped to plurality value {new_value!r} "
                f"(year {challenger_year} corroborated by "
                f"{challenger_votes} {_unit(challenger_votes)} vs {incumbent_votes})"
            )
        elif incumbent_votes > 1:
            verdict = "keeping the plurality value"
        else:
            verdict = "keeping the first"

        return self._format_date_disagreement_note(
            field_name, existing, new_value, values_str, verdict,
        )

    def merge_person_attrs(
        self,
        person_id: str,
        sources: list[str] | None = None,
        notes: list[str] | None = None,
        surnames: list[str] | None = None,
        fact_sources: dict[str, FactSource] | None = None,
        **scalar_attrs,
    ) -> None:
        person = self._people[person_id]
        if sources:
            for s in sources:
                if s and s not in person.sources:
                    person.sources.append(s)
        if notes:
            for n in notes:
                if n and n not in person.notes:
                    person.notes.append(n)
        if surnames:
            for s in surnames:
                if s:
                    person.surnames.add(normalize_display_casing(s))
        for field_name, value in scalar_attrs.items():
            if not value:
                continue
            # Provenance (R016): recorded exactly when a value wins the
            # merge -- first-set, a date refinement, or a plurality swap
            # that replaces it. An equal, conflicting, or place-merged
            # second value never overwrites the incumbent's provenance (the
            # citation must name the document whose value actually survives);
            # a field absent from fact_sources (or None there) records
            # nothing and overwrites nothing -- the honest-gap case,
            # exported without a SOUR citation rather than a fabricated one.
            new_source = fact_sources.get(field_name) if fact_sources else None
            existing = getattr(person, field_name, None)
            if not existing:
                # Places are stored under their canonical naming (the
                # first-listed spelling from the curated place groups), so
                # the export names a village the way the reviewed list
                # declares it. Person names are NOT canonicalized here --
                # they keep their source spelling.
                if field_name in _PLACE_FIELDS:
                    stored = canonical_place(value)
                    note = _place_merge_note(field_name, value)
                    if note and note not in person.notes:
                        person.notes.append(note)
                else:
                    stored = value
                setattr(person, field_name, stored)
                if new_source is not None:
                    person.fact_provenance[field_name] = new_source
                    if field_name in _DATE_FIELDS:
                        self._add_date_tally(
                            person_id, field_name, value, new_source.document_url
                        )
                continue
            if value == existing:
                if field_name in _DATE_FIELDS and new_source is not None:
                    self._add_date_tally(
                        person_id, field_name, existing, new_source.document_url
                    )
                continue  # incumbent's value and provenance both kept
            if field_name in _DATE_FIELDS and _date_refines(existing, value):
                # Same date, stated more precisely. Migrate the incumbent's
                # tally to the refined value key so future challengers
                # compare against the right count.
                if new_source is not None:
                    p_tallies = self._date_tallies.setdefault(person_id, {})
                    f_tallies = p_tallies.setdefault(field_name, {})
                    old_tally = f_tallies.pop(existing, set())
                    old_tally.add(new_source.document_url)
                    f_tallies[value] = old_tally
                setattr(person, field_name, value)
                if new_source is not None:
                    person.fact_provenance[field_name] = new_source
                # A refiner without provenance of its own leaves the
                # incumbent's citation in place rather than clearing it:
                # overwriting nothing is the honest choice when the more
                # precise value carries no text to attribute.
                continue
            if field_name in _DATE_FIELDS and _date_refines(value, existing):
                # The new value is less precise than the incumbent (the
                # incumbent already states this date at higher resolution):
                # silently discard, no note, no tally change.
                continue
            # A second, different value for a field that's already set.
            # M042/S05 (C1): a split identity keeps its own birth place.
            # The split itself was established by the record's own birth
            # data, so the place that split states is the identity's anchor;
            # a later document's conflicting place must not replace it (and
            # the value that loses stays visible as an evidence note). An
            # UNSPLIT same-named node keeps the ordinary honest-conflict note
            # below -- the guard narrows the split case only.
            if (
                field_name in _PLACE_FIELDS
                and self._is_split_identity(person_id)
                and _describe_conflict(field_name, existing, value) is not None
            ):
                label = _CONFLICT_FIELD_LABELS[field_name]
                source = (
                    new_source.document_url if new_source is not None
                    else "another document"
                )
                split_note = (
                    f"Split identity keeps its own {label} {existing!r}; ignored "
                    f"conflicting {label} {value!r} from {source} -- this identity "
                    "was split on birth data."
                )
                if split_note not in person.notes:
                    person.notes.append(split_note)
                continue
            # Far-year differences are flagged as a possible merged identity
            # (INV-02/INV-03) but never split here -- that is
            # resolve_identity_suffix's job.  Day/month disagreements and
            # within-threshold year differences apply the plurality policy:
            # track citation counts, swap to the majority value when the
            # challenger's distinct-document count exceeds the incumbent's,
            # and replace the per-field note with the updated tally summary.
            # Place-field disagreements leave a merge note unchanged.
            conflict_note = _describe_conflict(field_name, existing, value)
            if conflict_note is not None and field_name in _DEATH_FIELDS:
                # M047/S03: a death-only discrepancy on an identity already
                # merged here is a source disagreement, never a
                # merged-identity signal. Name + birth data (kept above) are
                # the identity anchors; both resolve-layer death splits (the
                # M032 death-before-birth impossibility and M050/S03's two
                # distinct dated death events) already happened in
                # resolve_identity_suffix before this merge. When the
                # death-year note cannot be stated in date form the plurality
                # path below still records a disagreement (and never the
                # merged-identity note).
                conflict_note = _describe_death_disagreement(field_name, existing, value)
            if conflict_note is None and field_name in _DATE_FIELDS:
                plurality_note = self._apply_date_plurality(
                    person, person_id, field_name, existing, value, new_source
                )
                if plurality_note:
                    # Replace, never accumulate, the one per-field disagreement
                    # note. The label can switch between "birth year" and
                    # "birth date" as later values differ on another
                    # component, so remove both spellings for this field.
                    prefixes = (
                        ("Sources disagree on death date", "Sources disagree on death year")
                        if field_name in _DEATH_FIELDS
                        else ("Sources disagree on birth date", "Sources disagree on birth year")
                    )
                    person.notes = [
                        n for n in person.notes if not n.startswith(prefixes)
                    ]
                    person.notes.append(plurality_note)
                continue
            if conflict_note is None and field_name in _PLACE_FIELDS:
                conflict_note = _describe_place_merge(field_name, existing, value)
            if conflict_note and conflict_note not in person.notes:
                person.notes.append(conflict_note)

    def record_marriage(
        self, person_a_id: str, person_b_id: str, year: str | None, place: str | None,
        fact_sources: dict[str, FactSource] | None = None,
    ) -> None:
        if not year and not place:
            return
        key = frozenset({person_a_id, person_b_id})
        existing_year, existing_place = self._marriages.get(key, (None, None))
        canonical = canonical_place(place) if place else None
        self._marriages[key] = (existing_year or year, existing_place or canonical)
        # Provenance (R016), mirroring merge_person_attrs' winner-record
        # rule: recorded exactly when this call's value wins the merge --
        # here that means the slot was empty, since marriage merging is
        # first-set only (no date-refinement path). A call whose value
        # loses never replaces the incumbent's provenance, and a winning
        # field absent from fact_sources (or None there) records nothing
        # and overwrites nothing -- the honest-gap case, exported without
        # a citation rather than a fabricated one.
        if fact_sources:
            for field_name, value, existing_value in (
                ("marriage_year", year, existing_year),
                ("marriage_place", place, existing_place),
            ):
                new_source = fact_sources.get(field_name)
                if value and not existing_value and new_source is not None:
                    self._marriage_provenance.setdefault(key, {})[field_name] = new_source

    def recorded_marriages(self) -> list[tuple[str, str, str | None, str | None, dict[str, FactSource]]]:
        """Every recorded marriage, in a deterministic order, with the
        provenance of each field a winning call supplied.

        Returns one ``(person_a_id, person_b_id, marriage_year,
        marriage_place, fact_sources)`` tuple per recorded marriage: the
        id pair is sorted within itself and the list is sorted, so a
        downstream export stays byte-deterministic regardless of the
        order record_marriage happened to be called in. The provenance
        dict is a copy -- mutating a returned dict must not corrupt the
        graph. Every recorded marriage is included, whatever the
        structural-family confidence that produced it: the review
        session covers all derivations, confident and not.
        """
        rows = []
        for key, (year, place) in self._marriages.items():
            ids = sorted(key)
            person_a = ids[0]
            person_b = ids[1] if len(ids) > 1 else ids[0]
            rows.append((person_a, person_b, year, place, dict(self._marriage_provenance.get(key, {}))))
        rows.sort(key=lambda row: (row[0], row[1]))
        return rows

    def would_create_cycle(self, parent_id: str, child_id: str) -> bool:
        """Would a parent_id -> child_id parent-child edge make someone
        their own ancestor? True if child_id is already recorded as an
        ancestor of parent_id (a path child_id -> ... -> parent_id
        already exists in the parent-child-only graph), which is only
        possible from a real document contradiction or -- far more
        commonly -- two distinct same-named people (e.g. across
        generations) having been merged into one Person by name-only
        identity matching."""
        if parent_id == child_id:
            return True
        if not self._parent_child_graph.has_node(child_id) or not self._parent_child_graph.has_node(parent_id):
            return False
        return nx.has_path(self._parent_child_graph, child_id, parent_id)

    def set_generation_root(self, person_id: str) -> None:
        """Anchor generation counting on the crawl subject, who is
        generation 0 by definition. Everyone else is placed relative to
        them as relationship edges arrive."""
        self._generation_root = person_id
        # D085: unconditional bump -- the root anchors every lineage()
        # classification ("self" vs everything else, and which component
        # the reachability sets are rooted at), so re-anchoring is a
        # topology change as far as the lineage sets are concerned.
        self._topology_version += 1
        self._assign_generation(person_id, 0)

    def generation(self, person_id: str) -> int | None:
        """This person's generation offset from the crawl subject, or
        None if no chain of relationships reaches them."""
        return self._generation.get(person_id)

    def _generation_neighbours(self, person_id: str):
        """(neighbour id, generation delta) for every relationship edge
        touching ``person_id``, in both directions -- an edge is just as
        walkable from its child end as from its parent end."""
        for other in self.g.successors(person_id):
            for _, data in self.g.get_edge_data(person_id, other).items():
                yield other, _GENERATION_DELTA[data["rel"].type]
        for other in self.g.predecessors(person_id):
            for _, data in self.g.get_edge_data(other, person_id).items():
                yield other, -_GENERATION_DELTA[data["rel"].type]

    def _assign_generation(self, person_id: str, generation: int) -> None:
        """Place ``person_id`` and everyone reachable from them who has
        no generation yet.

        First placement wins: this corpus contradicts itself often enough
        (the same name used across generations) that a later path back to
        the subject can disagree, and re-deriving on every edge would let
        one bad link shift a whole branch. A person is therefore assigned
        exactly once, which also keeps the total propagation work across
        a crawl linear in the size of the graph."""
        if person_id in self._generation:
            return
        self._generation[person_id] = generation
        pending = deque([person_id])
        while pending:
            current = pending.popleft()
            current_generation = self._generation[current]
            for other, delta in self._generation_neighbours(current):
                if other not in self._generation:
                    self._generation[other] = current_generation + delta
                    pending.append(other)

    def count_relatives(self, max_generations: int) -> int:
        """How many people are relatives of the crawl subject: reachable
        from them by some chain of relationships, and no more than
        ``max_generations`` above them. Descendants are not bounded here
        -- that is what the tree-search depth is for.

        Deliberately not ``len(connected_people(root))``, which counts
        the whole connected component and so grows to most of the corpus
        once marriages have welded the village's families together."""
        return sum(1 for gen in self._generation.values() if gen <= max_generations)

    def within_generation_limit(self, person_id: str, max_generations: int) -> bool:
        """Is this person close enough to the subject to be worth
        searching? Someone with no generation yet has no known path back
        to the subject at all, so there is nothing to be beyond the limit
        -- they are allowed through, and bounded by the tree-search depth
        like everyone else."""
        generation = self._generation.get(person_id)
        return generation is None or generation <= max_generations

    def descendants_of(self, person_ids: Iterable[str]) -> set[str]:
        """Every node reachable downward from any of ``person_ids`` via
        parent-child edges (the transitive closure over the
        parent-child-only graph).  Used by phase 2 (M027/S02) to compute
        the ancestor-anchored descendant scope from the collected direct
        ancestors.  Purely read-only on the pcg -- no memo bump needed
        (nothing here changes topology or identity)."""
        result: set[str] = set()
        stack = list(person_ids)
        while stack:
            pid = stack.pop()
            for child in self._parent_child_graph.successors(pid):
                if child not in result:
                    result.add(child)
                    stack.append(child)
        return result

    def activate_phase2(self) -> None:
        """M027/S02: re-anchor on the collected direct ancestors and mark
        the ancestor-anchored downward sweep active.

        Computes ``_phase2_descendants`` as everyone currently reachable
        downward from ``direct_ancestors`` via parent-child edges, then
        flips ``_phase2_active`` so ``is_phase2_descendant`` (and, through
        it, SearchQueue's classification and crawl.py's enqueue gates)
        start consulting the ancestor-anchored scope instead of
        root-relative lineage.  Idempotent: a second call is a no-op.  The
        scope grows afterward as ``add_relationship`` links a descendant
        parent to a newly-discovered child.

        Does not bump ``_topology_version``: activation changes no node,
        edge or generation root -- it only computes a read-only reachable
        set, and the phase-2 classification lives outside the lineage
        memo (which stays root-relative)."""
        if self._phase2_active:
            return
        self._phase2_descendants = self.descendants_of(self.direct_ancestors)
        self._phase2_active = True

    def is_phase2_descendant(self, person_id: str) -> bool:
        """True only while phase 2 is active and ``person_id`` is a
        descendant of the collected direct-ancestor set -- the
        ancestor-anchored classification, distinct from root-relative
        ``lineage()`` (a root sibling like August is ``"collateral"`` by
        lineage but a phase-2 descendant).  Always False under
        direct-first/bfs and before ``activate_phase2`` runs."""
        return self._phase2_active and person_id in self._phase2_descendants

    def lineage(self, person_id: str) -> Lineage:
        """Classify ``person_id`` relative to the crawl root using
        parent-child reachability only.

        Spouse and sibling edges never confer ancestry: a sibling of the
        root is ``"collateral"``, not ``"ancestor"``, regardless of any
        generation label. The generation number is deliberately not
        consulted because it conflates an uncle (generation +1, same as a
        parent) with a direct ancestor.

        ``"unconnected"`` is an honest "no known parent-child path yet" --
        a normal state during an incomplete crawl. S02 must keep this
        distinct from ``"collateral"``: ``"unconnected"`` means *no
        parent-child edge at all*, while ``"collateral"`` means *reachable
        via a shared ancestor or lateral edge, but not on the direct
        line*.

        D085 per-version precompute: after those two checks, the answer
        comes from three *root-centric reachability sets* built lazily by
        _rebuild_lineage_sets whenever _topology_version has moved since
        they were last built -- two pcg traversals (ancestors/descendants
        of the root) plus one component walk on the undirected view, once
        per topology bump instead of two nx.has_path BFS and a full
        non-view to_undirected() deepcopy per call. The self-check must
        stay FIRST: nx.ancestors/nx.descendants exclude the source node,
        so a cycle containing the root would otherwise fall through to the
        collateral set (component membership includes the root).
        Ancestor membership is checked before descendant membership so a
        node on a forced pcg cycle classifies as it always did ("ancestor",
        matching the old has_path(pcg, person_id, root)-first priority).
        Invalidation contract for future mutation paths: any code that
        adds a node, edge, or re-anchors the generation root must bump
        _topology_version at the site that performs the change (and node
        creation bumps _identity_version, for SearchQueue's resolve
        memo), or every memo silently serves stale classifications.
        """
        root = self._generation_root
        if root is None:
            return "unconnected"
        if person_id == root:
            return "self"
        if self._lineage_sets_version != self._topology_version:
            self._rebuild_lineage_sets(root)
        if person_id in self._lineage_ancestors:
            return "ancestor"
        if person_id in self._lineage_descendants:
            return "descendant"
        if person_id in self._lineage_component:
            return "collateral"
        return "unconnected"

    def _rebuild_lineage_sets(self, root: str) -> None:
        """The one D085 lineage-memo rebuild: three root-centric
        reachability sets, keyed to self._topology_version. nx.ancestors /
        nx.descendants RAISE NetworkXError when the root is not a pcg node
        (e.g. a root reached only by spouse/sibling welds), so the
        pcg.has_node(root) guard the old per-call formula carried stays as
        the emptiness branch -- a root outside the pcg makes every other
        person collateral-or-unconnected via the component walk alone."""
        pcg = self._parent_child_graph
        if pcg.has_node(root):
            self._lineage_ancestors = nx.ancestors(pcg, root)
            self._lineage_descendants = nx.descendants(pcg, root)
        else:
            self._lineage_ancestors = set()
            self._lineage_descendants = set()
        # The same view-based walk connected_people() uses -- no deepcopy.
        # root is always a node of self.g (set_generation_root walks
        # self.g.successors on it), so the view walk cannot miss it.
        self._lineage_component = nx.node_connected_component(
            self.g.to_undirected(as_view=True), root
        )
        self._lineage_sets_version = self._topology_version

    def relation_types_between(self, person_a_id: str, person_b_id: str) -> set[str]:
        """Every relationship type already recorded between these two
        people, checking both edge directions -- parent-child is stored
        directionally (parent -> child), while spouse/sibling are
        conceptually symmetric but still only ever stored one way."""
        types: set[str] = set()
        for _, data in self.g.get_edge_data(person_a_id, person_b_id, default={}).items():
            types.add(data["rel"].type)
        for _, data in self.g.get_edge_data(person_b_id, person_a_id, default={}).items():
            types.add(data["rel"].type)
        return types

    def resolve_relation_type_conflict(
        self, person_a_id: str, person_b_id: str, proposed_type: str,
    ) -> tuple[str, str] | None:
        """Dispose of a proposed relationship type that contradicts one
        already recorded between the same two people (M042/S04, D2), using
        the parent-PAIR data as the tie-breaker instead of first-wins.

        Returns ``(winner_type, note)`` when the conflict is specifically a
        parent-child-vs-sibling contradiction, else None (the caller keeps
        today's check_structural_integrity rejection for every other
        conflict). A shared recorded parent set is positive evidence for
        the sibling reading; the two people cannot then also be parent and
        child -- so the sibling edge stands and the parent-child proposal
        is withheld. Without a shared parent set, the explicit parent-cell
        evidence behind the parent-child proposal wins and the name-derived
        sibling edge is withheld. Either way the losing side carries the
        returned note on both endpoints -- nothing is dropped silently."""
        existing = self.relation_types_between(person_a_id, person_b_id) - {proposed_type}
        if not existing:
            return None
        if proposed_type == "parent-child" and "sibling" in existing:
            pcg = self._parent_child_graph
            parents_a = set(pcg.predecessors(person_a_id)) if pcg.has_node(person_a_id) else set()
            parents_b = set(pcg.predecessors(person_b_id)) if pcg.has_node(person_b_id) else set()
            if parents_a & parents_b:
                return (
                    "sibling",
                    "these two share a recorded parent, so the stated sibling edge stands -- "
                    "this parent-child claim is withheld as contradictory",
                )
            return (
                "parent-child",
                "the stated parent-child record wins over a name-derived sibling edge that "
                "shares no recorded parent -- the sibling edge is withheld as contradictory",
            )
        return None

    def would_exceed_max_parents(self, child_id: str, parent_id: str) -> bool:
        """Would linking parent_id as a parent of child_id give child_id
        more than MAX_PARENTS_PER_CHILD *distinct* recorded parents?
        Real biological parents come in pairs; a 3rd distinct parent
        recorded for the same child is essentially always a name
        collision (a step-parent from a remarriage, in ODESSA's own
        family-sheet format, gets their own separate sheet/FAM rather
        than a 3rd slot on this one), not a legitimate blended family."""
        if not self._parent_child_graph.has_node(child_id):
            return False
        existing_parents = set(self._parent_child_graph.predecessors(child_id))
        if parent_id in existing_parents:
            return False
        return len(existing_parents) >= MAX_PARENTS_PER_CHILD

    def check_structural_integrity(
        self, person_a_id: str, person_b_id: str, rel_type: RelationType
    ) -> str | None:
        """Topology-only checks run before a new relationship edge is
        added, independent of any date-based plausibility check (see
        sanity.py). Returns a human-readable rejection reason, or None
        if the edge is fine to add."""
        conflicting_types = self.relation_types_between(person_a_id, person_b_id) - {rel_type}
        if conflicting_types:
            return (
                f"already recorded as {'/'.join(sorted(conflicting_types))} between these two people -- "
                f"can't also be {rel_type}"
            )
        if rel_type == "parent-child":
            if self.would_create_cycle(person_a_id, person_b_id):
                return (
                    "would make someone their own ancestor -- almost certainly two different "
                    "same-named people (e.g. across generations) merged into one"
                )
            if self.would_exceed_max_parents(person_b_id, person_a_id):
                return (
                    f"child already has {MAX_PARENTS_PER_CHILD} recorded parents -- a 3rd distinct "
                    "parent is very likely a different, same-named person merged in error"
                )
        return None

    def add_relationship(self, rel: Relationship) -> None:
        for _, data in self.g.get_edge_data(rel.person_a, rel.person_b, default={}).items():
            existing: Relationship = data["rel"]
            if (
                existing.type == rel.type
                and existing.evidence.document_url == rel.evidence.document_url
                and existing.evidence.pattern_name == rel.evidence.pattern_name
            ):
                return  # already recorded from this exact evidence
        undirected = rel.type in ("spouse", "sibling")
        self.g.add_edge(rel.person_a, rel.person_b, rel=rel, undirected=undirected)
        if rel.type == "parent-child":
            self._parent_child_graph.add_edge(rel.person_a, rel.person_b)
            # M027/S02: a descendant's newly-linked child joins the
            # ancestor-anchored phase-2 scope (the downward sweep discovers
            # deeper descendants as it searches).  Inactive under
            # direct-first/bfs and before activate_phase2 runs, so this
            # mutates nothing there.
            if self._phase2_active and rel.person_a in self._phase2_descendants:
                self._phase2_descendants.add(rel.person_b)
        # D085: bumped only here -- the duplicate-evidence early return
        # above mutates nothing, so bumping there would only waste rebuilds.
        self._topology_version += 1

        # This edge may be the one that first connects either end back to
        # the subject, in whichever direction it happens to point.
        delta = _GENERATION_DELTA[rel.type]
        a_generation = self._generation.get(rel.person_a)
        b_generation = self._generation.get(rel.person_b)
        if a_generation is not None and b_generation is None:
            self._assign_generation(rel.person_b, a_generation + delta)
        elif b_generation is not None and a_generation is None:
            self._assign_generation(rel.person_a, b_generation - delta)

    def people(self):
        return self._people.values()

    def get_person(self, person_id: str) -> Person:
        return self._people[person_id]

    def relationships(self):
        for _, _, data in self.g.edges(data=True):
            yield data["rel"]

    def connected_people(self, root_id: str) -> set[str]:
        """Every person reachable from ``root_id`` via any relationship
        edge (spouse, parent-child, or sibling; any confidence),
        direction ignored -- the crawl subject's actual family-tree
        component. A same-named person whose document conflicted with
        the subject (see subject_visit_conflict) or was otherwise
        rejected still gets its own Person node via get_or_create_person,
        but never an edge tying it back to this tree -- this is what
        write_gedcom's ``only_person_ids`` filters out for the
        subject-relatives-only export."""
        if root_id not in self.g:
            return {root_id}
        return set(nx.node_connected_component(self.g.to_undirected(as_view=True), root_id))

    def families(self, min_confidence: float = 0.0) -> list[FamilyGroup]:
        """Derive FAM-shaped groups from spouse and parent-child edges at
        or above ``min_confidence``. Single-parent and childless-couple
        groups are valid; sibling-only relationships (no shared parent)
        cannot become a structural FAM and are left to NOTE cross-refs."""
        spouse_pairs: dict[frozenset[str], float] = {}
        parent_child: list[tuple[str, str, float]] = []

        for rel in self.relationships():
            if rel.confidence < min_confidence:
                continue
            if rel.type == "spouse":
                key = frozenset({rel.person_a, rel.person_b})
                spouse_pairs[key] = max(spouse_pairs.get(key, 0.0), rel.confidence)
            elif rel.type == "parent-child":
                parent_child.append((rel.person_a, rel.person_b, rel.confidence))

        groups: dict[frozenset[str], FamilyGroup] = {}
        next_fam_id = 1

        def group_for(key: frozenset[str], confidence: float, note: str | None = None) -> FamilyGroup:
            nonlocal next_fam_id
            if key not in groups:
                groups[key] = FamilyGroup(id=f"F{next_fam_id}", confidence=confidence)
                next_fam_id += 1
                if note:
                    groups[key].notes.append(note)
            else:
                groups[key].confidence = max(groups[key].confidence, confidence)
            return groups[key]

        for pair_key, confidence in spouse_pairs.items():
            group_for(pair_key, confidence)

        # index children by their set of known parents
        parent_sets: dict[str, set[str]] = {}
        for parent_id, child_id, confidence in parent_child:
            parent_sets.setdefault(child_id, set()).add(parent_id)

        child_confidence: dict[tuple[str, str], float] = {
            (p, c): conf for p, c, conf in parent_child
        }

        for child_id, parents in parent_sets.items():
            key = frozenset(parents)
            confs = [child_confidence[(p, child_id)] for p in parents]
            note = None
            if len(parents) == 2 and key not in spouse_pairs:
                note = "inferred family grouping: no direct spousal evidence between parents"
            group = group_for(key, min(confs), note=note)
            if child_id not in group.child_ids:
                group.child_ids.append(child_id)

        # assign husb/wife/single-parent slots
        for key, group in groups.items():
            parent_ids = [pid for pid in key]
            if len(parent_ids) == 2:
                a, b = sorted(parent_ids)
                sex_a = self._people[a].sex
                sex_b = self._people[b].sex
                if sex_a and sex_a == sex_b:
                    # Two parents carrying the *same* recorded sex can't be
                    # ordinary extraction noise: sex is only ever set from an
                    # explicit husband:/wife:/father:/mother: row label on a
                    # family sheet, never guessed from a name. So one of these
                    # two parents is already wrong before it got here -- a
                    # mis-parsed table row, or two same-named people merged
                    # into one by name-only identity matching. Neither parent
                    # is dropped (this project keeps the data and flags it for
                    # a human), and GEDCOM offers exactly one HUSB and one
                    # WIFE slot, so one of them necessarily lands in a slot
                    # contradicting their recorded sex. The tie goes to the
                    # lower person id purely so the same graph always exports
                    # the same way -- it carries no claim about either
                    # person -- and the note below says so, pointing the
                    # reviewer at the upstream mistake rather than hiding it
                    # behind a plausible-looking FAM record.
                    group.husb_id, group.wife_id = a, b
                    group.notes.append(
                        f"Both recorded parents have the same recorded sex ({sex_a}) -- one of them "
                        "is very likely a mis-parsed source row or a wrongly merged same-named "
                        "person. The HUSB/WIFE assignment here is arbitrary; verify both parents "
                        "against the source documents."
                    )
                elif not sex_a and not sex_b:
                    # Two parents with NO recorded sex at all is the ordinary
                    # missing-data case, unlike the same-sex branch above: sex
                    # is only ever set from an explicit husband:/wife:/
                    # father:/mother: row label, so absence means the source
                    # simply never stated it. That is not evidence of an
                    # upstream mis-parse -- but GEDCOM still offers exactly
                    # one HUSB and one WIFE slot, so one of them lands in a
                    # slot no evidence supports. Neither parent is dropped and
                    # no edge is removed; the note is what makes the arbitrary
                    # slotting honest instead of implying a confidence the
                    # extraction does not have. The tie goes to the lower
                    # person id purely so the same graph always exports the
                    # same way -- it carries no claim about either person --
                    # and the note below says so. The wording deliberately
                    # shares no leading phrase with the same-sex note so a
                    # reviewer can tell the two conditions apart by note text
                    # alone. Every such pair is noted: no count, no cap, no
                    # threshold.
                    group.husb_id, group.wife_id = a, b
                    group.notes.append(
                        "Neither recorded parent has a recorded sex -- the HUSB/WIFE assignment "
                        "here is arbitrary (lower person id first) and follows from no stated "
                        "father/mother evidence. Verify both parents against the source documents."
                    )
                elif sex_a == "F" and sex_b != "F":
                    group.wife_id, group.husb_id = a, b
                else:
                    group.husb_id, group.wife_id = a, b
            elif len(parent_ids) == 1:
                (only,) = parent_ids
                if self._people[only].sex == "F":
                    group.wife_id = only
                else:
                    group.husb_id = only
            if key in self._marriages:
                group.marriage_year, group.marriage_place = self._marriages[key]
                group.marriage_provenance = dict(self._marriage_provenance.get(key, {}))

        return list(groups.values())

    def spouses_of(self, person_id: str) -> list[str]:
        """The spouse person_ids linked to ``person_id`` by spouse edges,
        in deterministic numeric-id order.

        Spouse edges are symmetric and stored canonically (see
        build_relationship), so a spouse may sit on either end of an
        edge; both are checked. Purely read-only -- nothing here changes
        topology or identity, so no memo bump is needed."""
        spouse_ids: set[str] = set()
        for rel in self.relationships():
            if rel.type != "spouse":
                continue
            if rel.person_a == person_id:
                spouse_ids.add(rel.person_b)
            elif rel.person_b == person_id:
                spouse_ids.add(rel.person_a)
        return sorted(spouse_ids, key=lambda pid: int(pid[1:]))

    def children_of(self, person_id: str) -> list[str]:
        """The child person_ids of ``person_id`` via parent-child edges
        (which always point parent -> child, see build_relationship), in
        deterministic numeric-id order. Read-only -- no memo bump needed."""
        child_ids: set[str] = set()
        for rel in self.relationships():
            if rel.type == "parent-child" and rel.person_a == person_id:
                child_ids.add(rel.person_b)
        return sorted(child_ids, key=lambda pid: int(pid[1:]))

    def parents_of(self, person_id: str) -> list[str]:
        """The parent person_ids of ``person_id`` via parent-child edges,
        in deterministic numeric-id order. The inverse of ``children_of``;
        read-only, so no memo bump is needed."""
        return sorted(self._recorded_parents(person_id), key=lambda pid: int(pid[1:]))

    def existing_identities(
        self, given: str, surname: str, variant_table: VariantTable,
    ) -> tuple[Person, ...]:
        """Every person already recorded under this canonical name -- the
        default identity plus any split-off identities -- WITHOUT creating
        one. Read-only (M050/S04 T04).

        The crawl's couple-first mother rule needs to ask what a parent
        cell's name already denotes before it decides whether to mint a
        fresh mother identity; ``get_or_create_person`` cannot answer that
        question without answering it by creating the node. The scan is the
        same rare-path identity-index read ``identity_variants`` documents."""
        key = person_identity_key(
            normalize_display_casing(given),
            normalize_display_casing(surname),
            variant_table,
        )
        if not key.is_matchable:
            return ()
        ids = {
            person_id
            for (v_given, v_surname, _suffix), person_id in self._identity_index.items()
            if v_given == key.given and v_surname == key.surname
        }
        return tuple(self._people[pid] for pid in sorted(ids, key=lambda pid: int(pid[1:])))

    def _childbearing_window(self, person_id: str, spouse_id: str) -> tuple[int, int] | None:
        """The (first, last) recorded birth year of the children this person
        shares with ``spouse_id``, or None when no such child states a year.

        "Shares" means both people are recorded parents of the child -- the
        parent-pair data the record itself states, never a name guess. A
        missing/unparseable birth year contributes nothing (absence of
        evidence is not evidence of absence), so a childbearing window exists
        only when the record actually dates the children of this union."""
        years: list[int] = []
        for child_id in self.children_of(person_id):
            if not self._parent_child_graph.has_node(child_id):
                continue
            parents = set(self._parent_child_graph.predecessors(child_id))
            if spouse_id not in parents:
                continue
            year = _extract_year(self._people[child_id].birth_year)
            if year is not None:
                years.append(year)
        if not years:
            return None
        return (min(years), max(years))

    def concurrent_spouse_conflict(
        self, person_id: str, candidate_spouse_id: str,
    ) -> str | None:
        """The existing spouse whose recorded childbearing window overlaps
        the window shared with ``candidate_spouse_id``, or None.

        Two wives whose dated children interleave cannot be two marriages of
        one man (M042/S05's spouse-consistency rule): the record's own
        childbearing years are the evidence that two same-named men were
        fused. A spouse with no dated children has no window and conflicts
        with nothing -- the ordinary remarriage case must not be split. Read
        only; the caller decides between splitting and withholding."""
        candidate_window = self._childbearing_window(person_id, candidate_spouse_id)
        if candidate_window is None:
            return None
        for spouse_id in self.spouses_of(person_id):
            if spouse_id == candidate_spouse_id:
                continue
            window = self._childbearing_window(person_id, spouse_id)
            if window is not None and _windows_overlap(window, candidate_window):
                return spouse_id
        return None

    def spouse_set_has_birth_year_conflict(
        self, person_id: str, candidate_spouse_id: str | None = None,
    ) -> bool:
        """Would this person's spouse set -- optionally including one new
        candidate -- contain a pair of birth years far enough apart for the
        post-crawl ``split_fused_spouses`` pass to separate?

        The crawl's three-spouse cap must not preempt that split (M044/S02).
        A single no-year candidate can still belong to a cluster while two
        existing spouses conflict with each other, so this checks every pair
        in the combined set, not just the candidate against the incumbents.
        A missing year conflicts with nothing, exactly as in
        ``_spouse_years_conflict``."""
        spouse_ids = self.spouses_of(person_id)
        if candidate_spouse_id is not None and candidate_spouse_id not in spouse_ids:
            spouse_ids = spouse_ids + [candidate_spouse_id]
        for index, spouse_a in enumerate(spouse_ids):
            for spouse_b in spouse_ids[index + 1:]:
                if _spouse_years_conflict(
                    self._people[spouse_a].birth_year,
                    self._people[spouse_b].birth_year,
                ):
                    return True
        return False

    def split_concurrent_spouse_cluster(
        self, person_id: str, spouse_id: str,
    ) -> str:
        """Split the family built around ``spouse_id`` off ``person_id`` onto
        a fresh same-named identity and return it (M042/S05).

        Used only after ``concurrent_spouse_conflict`` proved the two
        spouses' childbearing windows overlap: the record's own children are
        the evidence that these are two same-named people, so the second
        union gets its own identity. The spouse edge, the shared children and
        the recorded marriage move with the cluster; the split identity does
        NOT inherit the original's vital data (inherit_vitals=False) -- the
        second record stated none of its own, and copying the first person's
        dates onto it would fabricate facts. INV-03 shape: the original node
        keeps the first family and is never dropped.

        Like ``_split_off_spouse_cluster`` in the fused-spouse pass, the new
        identity is deliberately NOT added to ``_identity_index``: there is
        no canonical birth-data suffix to index under. A later mention of the
        same bare name therefore resolves to the default identity again; the
        next family that document states gets its own split through the same
        concurrent-window rule, but a repeat mention of an ALREADY-split
        second family cannot rejoin it. That residual is the same shape the
        fused-spouse pass already records and is left to the human merge
        (INV-02's conservative duplicate)."""
        return self._split_off_spouse_cluster(
            person_id, [spouse_id], inherit_vitals=False,
            split_reason=(
                "Identity kept distinct from another same-named person: split off because this "
                "person's recorded marriages have overlapping childbearing windows (two wives "
                "with dated, interleaving children) -- verify this split is correct."
            ),
        )

    def split_fused_spouses(self) -> int:
        """Split every person linked to spouses with conflicting birth
        years into one identity per conflict-free spouse cluster.

        The fused-spouse defect (docs/open_tasks.md "Second instance of
        the same defect, more severe (a fused spouse)"): name-only
        identity matching (INV-02) merges two *different* same-named
        people -- e.g. two Karl Lindemanns -- into one Person node, each
        with their own spouse of a different generation. The spouses'
        birth years sit more than CONFLICTING_YEAR_GAP_THRESHOLD apart,
        which is the only signal left once the people themselves have
        been fused: their own birth data is gone (it was never kept
        apart), but their spouses' is not.

        For each person with >=2 spouses, cluster those spouses by birth
        year (_cluster_spouses_by_birth): two spouses >threshold apart
        land in different clusters, while a no-birth-year spouse
        conflicts with nothing and stays with the first compatible
        cluster. The first (compatible) cluster stays on the original
        identity; every additional cluster is split off onto a fresh
        Person (_split_off_spouse_cluster) that re-routes that cluster's
        spouse edges and the children whose co-parent sits in the
        cluster. A person whose spouses are all compatible (or carry no
        year) keeps one identity -- that is the ordinary remarriage
        case, which must not be split.

        Returns the number of new identities created. Idempotent: a
        second call finds no remaining conflicting-spouse person and
        returns 0. The snapshot of person ids is taken up front, because
        each split-off identity holds exactly one conflict-free cluster
        and so can never itself need a further split.

        D085: a split bumps _identity_version once (the new Person) and
        _topology_version once per split (the edge moves), via
        _split_off_spouse_cluster."""
        splits = 0
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            spouse_ids = self.spouses_of(person_id)
            if len(spouse_ids) < 2:
                continue
            clusters = _cluster_spouses_by_birth(self, spouse_ids)
            if len(clusters) < 2:
                continue
            for cluster in clusters[1:]:
                self._split_off_spouse_cluster(person_id, cluster)
                splits += 1
        return splits

    def _split_off_spouse_cluster(
        self, person_id: str, spouse_cluster: list[str], *,
        inherit_vitals: bool = True, split_reason: str | None = None,
    ) -> str:
        """Split one conflict-free spouse cluster off ``person_id`` onto a
        fresh identity, and return the new person's id.

        The new Person copies the original's attributes (name spellings,
        sex, vital data, sources, provenance, depth) and gains the
        'Identity kept distinct ... split off because this person is
        linked to spouses with conflicting birth data' note, so the
        split is reviewable in every export exactly like the existing
        identity-suffix splits. It is deliberately NOT added to
        _identity_index: the crawl that fused these people has already
        finished, and there is no canonical suffix to index under (the
        two people's own birth data was never kept apart) -- a repeat
        mention would collide with the default key.

        Then the cluster's spouse edges move from the original onto the
        new identity (including the marriage record), and every child of
        the original whose co-parent sits in the cluster follows, so the
        split-off identity carries a complete, internally consistent
        family of its own rather than a spouse with no children. INV-03
        shape: the original person is never dropped -- it keeps the
        first compatible cluster and simply loses the conflicting ones.

        Bumps _identity_version once (the new Person) and
        _topology_version once (the edge moves), satisfying the D085
        contract that every node creation / edge mutation invalidates the
        matching memo."""
        original = self._people[person_id]
        new_id = self._new_id()
        new_person = Person(
            id=new_id,
            primary_given=original.primary_given,
            primary_surname=original.primary_surname,
            given_names=set(original.given_names),
            surnames=set(original.surnames),
            sex=original.sex,
            birth_year=original.birth_year if inherit_vitals else None,
            birth_place=original.birth_place if inherit_vitals else None,
            death_year=original.death_year if inherit_vitals else None,
            death_place=original.death_place if inherit_vitals else None,
            # M045: a war-death reading is vital data too; a split identity
            # copies it (and its kind) alongside the dated death fields so
            # the split does not silently drop what the source stated.
            death_context=original.death_context if inherit_vitals else None,
            death_kind=original.death_kind if inherit_vitals else None,
            notes=list(original.notes),
            sources=list(original.sources),
            depth_discovered=original.depth_discovered,
            fact_provenance=dict(original.fact_provenance) if inherit_vitals else {},
        )
        new_person.notes.append(
            split_reason
            or (
                "Identity kept distinct from another same-named person: split off because this "
                "person is linked to spouses with conflicting birth data -- verify this split "
                "is correct."
            )
        )
        self._people[new_id] = new_person
        self.g.add_node(new_id)
        # A split identity occupies the same tree slot as its original, so
        # it inherits the generation (when one has been assigned).
        if person_id in self._generation:
            self._generation[new_id] = self._generation[person_id]
        # D085: the new Person is the identity mutation.
        self._identity_version += 1

        spouse_set = set(spouse_cluster)
        for spouse_id in spouse_cluster:
            self._move_spouse_edges(person_id, new_id, spouse_id)
        for child_id in self.children_of(person_id):
            co_parents = set(self._parent_child_graph.predecessors(child_id)) - {person_id}
            if co_parents & spouse_set:
                self._move_child_edge(person_id, new_id, child_id)

        # D085: the edge moves are the topology mutation (one bump, not
        # one per edge).
        self._topology_version += 1
        return new_id

    def _move_spouse_edges(self, old_id: str, new_id: str, spouse_id: str) -> None:
        """Re-point every spouse edge between ``old_id`` and ``spouse_id``
        onto ``new_id`` (in place of ``old_id``), keeping the symmetric
        canonical endpoint order and moving the recorded marriage and its
        provenance alongside the edge."""
        for u, v in ((old_id, spouse_id), (spouse_id, old_id)):
            if not self.g.has_edge(u, v):
                continue
            for key, data in list(self.g.get_edge_data(u, v).items()):
                rel = data["rel"]
                if rel.type != "spouse":
                    continue
                self.g.remove_edge(u, v, key=key)
                a = new_id if rel.person_a == old_id else rel.person_a
                b = new_id if rel.person_b == old_id else rel.person_b
                a, b = _symmetric_endpoint_order(a, b)
                moved = Relationship(
                    type=rel.type, person_a=a, person_b=b,
                    confidence=rel.confidence, evidence=rel.evidence,
                )
                self.g.add_edge(a, b, rel=moved, undirected=True)
        self._move_marriage(old_id, new_id, spouse_id)

    def _move_child_edge(self, old_id: str, new_id: str, child_id: str) -> None:
        """Re-point every parent-child edge ``old_id -> child_id`` onto
        ``new_id -> child_id``, and keep the parent-child-only graph in
        step so lineage / cycle checks still see the correct ancestry."""
        if self.g.has_edge(old_id, child_id):
            for key, data in list(self.g.get_edge_data(old_id, child_id).items()):
                rel = data["rel"]
                if rel.type != "parent-child":
                    continue
                self.g.remove_edge(old_id, child_id, key=key)
                moved = Relationship(
                    type=rel.type, person_a=new_id, person_b=child_id,
                    confidence=rel.confidence, evidence=rel.evidence,
                )
                self.g.add_edge(new_id, child_id, rel=moved, undirected=False)
        if self._parent_child_graph.has_edge(old_id, child_id):
            self._parent_child_graph.remove_edge(old_id, child_id)
        self._parent_child_graph.add_edge(new_id, child_id)

    def _move_marriage(self, old_id: str, new_id: str, spouse_id: str) -> None:
        """Move the recorded marriage (and its provenance) for the couple
        ``{old_id, spouse_id}`` to ``{new_id, spouse_id}``, so the
        split-off identity's family still exports its MARR data."""
        old_key = frozenset({old_id, spouse_id})
        new_key = frozenset({new_id, spouse_id})
        if old_key in self._marriages:
            self._marriages[new_key] = self._marriages.pop(old_key)
        if old_key in self._marriage_provenance:
            self._marriage_provenance[new_key] = self._marriage_provenance.pop(old_key)

    # ------------------------------------------------------------------
    # Post-crawl family consistency and event linking (M050/S05 T03)
    # ------------------------------------------------------------------

    def reconcile_family_consistency(
        self, variant_table: VariantTable, logger: logging.Logger | None = None,
    ) -> list[FamilyConsistencyChange]:
        """Final family-consistency pass, run after fact ingestion and
        before export.

        The crawl resolves each document in isolation, so a family that
        spans several same-named identities can still be internally
        inconsistent when the last document is merged: a child attached to
        the grandfather instead of the father, a death event left on the
        wrong generation, duplicate identities for one person, a birth and
        death record on two same-named child nodes, and parent-child edges
        whose dates the moves have made impossible. This pass reconciles
        those at graph level, using only the machinery's own comparisons
        (``parse_date``, ``normalize_place``, ``sanity.check_parent_child``,
        ``person_identity_key``) -- no edit distance, no new similarity
        heuristic.

        Six ordered sub-passes:

        1. reassign a child's duplicate/wrong-generation father to the
           father whose recorded spouse is the child's resolved mother;
        2. move a dated death event off a child who has children born after
           it onto the parent whose recorded origin the death remark
           matches;
        3. merge duplicate identities for one person when birth data and
           parent pair agree and the duplicate carries no independent facts
           (a hollow death-move remnant, or a restatement with no family);
        4. link a same-named child's separate birth and death records when
           the death falls after the birth inside a plausible child
           lifespan;
        5. withhold parent-child edges whose parent death now precedes the
           child's birth (INV-03: edge rejected, both people kept);
        6. emit one DEBUG ledger line per correction -- person ids, reason
           code and stated years only, never a name or document text.

        Returns the recorded changes in application order. Safe to call more
        than once: every sub-pass is keyed on a still-present inconsistency,
        so a second call finds nothing left to do.
        """
        log = logger or logging.getLogger(__name__)
        changes: list[FamilyConsistencyChange] = []

        self._reconcile_children_with_mothers(changes, log)
        self._reassign_impossible_death_events(variant_table, changes, log)
        self._merge_duplicate_identities(variant_table, changes, log)
        self._link_child_birth_death_records(variant_table, changes, log)
        self._withhold_impossible_parent_child_edges(changes, log)
        return changes

    @staticmethod
    def _record_consistency_change(
        changes: list[FamilyConsistencyChange],
        logger: logging.Logger,
        action: str,
        reason: str,
        person_id: str,
        related_ids: tuple[str, ...] = (),
        birth_year: str | None = None,
        death_year: str | None = None,
    ) -> FamilyConsistencyChange:
        """Append one change and write its name-free DEBUG ledger line."""
        change = FamilyConsistencyChange(
            action=action,
            reason=reason,
            person_id=person_id,
            related_ids=tuple(related_ids),
            birth_year=birth_year,
            death_year=death_year,
        )
        changes.append(change)
        logger.debug(
            "[family-consistency] action=%s reason=%s person=%s related=%s "
            "birth=%s death=%s",
            action,
            reason,
            person_id,
            ",".join(related_ids) if related_ids else "-",
            birth_year or "-",
            death_year or "-",
        )
        return change

    def _reconcile_children_with_mothers(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Re-point a child's wrong-generation father onto the father whose
        recorded spouse is the child's resolved mother.

        The corpus states a register child row's father as a bare same-name
        cell (``Peter``), so one name can denote both a father and his son.
        Two father edges on one child are therefore the clear failure: the
        row attached the child to both generations. When exactly one of
        those fathers is the sole recorded spouse of the child's recorded
        mother, that father is the positive statement -- his wife is the
        child's mother -- and the other father edges are removed (INV-03:
        the people stay, the wrong edge goes).

        A single father edge is left untouched unless the corpus also
        records the mother's marriage to a different father and the child's
        birth falls on or after that marriage: then the earlier edge is the
        same wrong-generation attachment and is moved. A child born before
        the mother's recorded remarriage keeps its recorded father (the
        ordinary previous-marriage case, not a generation mistake)."""
        for child_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if child_id not in self._people:
                continue
            parents = self.parents_of(child_id)
            mothers = [pid for pid in parents if self._people[pid].sex == "F"]
            if len(mothers) != 1:
                continue
            mother_id = mothers[0]
            spouses = self.spouses_of(mother_id)
            if len(spouses) != 1:
                continue
            father_id = spouses[0]
            if father_id == mother_id:
                continue
            fathers = [pid for pid in parents if pid != mother_id]
            if not fathers or fathers == [father_id]:
                continue

            if len(fathers) >= 2:
                # One child cannot have two fathers. Keep the mother's
                # recorded spouse when it is one of them; without that
                # positive tie the pair is left for a human (INV-02).
                if father_id not in fathers:
                    continue
            else:
                # A single wrong-generation father: only a recorded marriage
                # that begins no later than the child's birth justifies the
                # move (a previous marriage must keep its own father).
                child_birth = parse_date(self._people[child_id].birth_year)
                marriage_year = self._marriages.get(frozenset({mother_id, father_id}), (None, None))[0]
                marriage = parse_date(marriage_year)
                if child_birth is None or marriage is None:
                    continue
                if child_birth.year < marriage.year:
                    continue

            if self.would_create_cycle(father_id, child_id):
                continue
            moved_from = []
            for old_id in fathers:
                if old_id == father_id:
                    continue
                if self._repoint_parent_edges(old_id, father_id, child_id):
                    moved_from.append(old_id)
            if moved_from:
                self._record_consistency_change(
                    changes, logger,
                    action="reassign-child",
                    reason=("duplicate-father" if len(fathers) >= 2 else "mother-spouse"),
                    person_id=child_id,
                    related_ids=(mother_id, father_id, *moved_from),
                    birth_year=self._people[child_id].birth_year,
                )

    def _repoint_parent_edges(self, old_id: str, new_id: str, child_id: str) -> bool:
        """Move every parent-child edge ``old_id -> child_id`` onto
        ``new_id -> child_id``, preserving each edge's evidence and
        dropping only exact duplicates. Returns True when at least one edge
        moved."""
        moved = False
        for key, data in list(self.g.get_edge_data(old_id, child_id, default={}).items()):
            rel = data["rel"]
            if rel.type != "parent-child":
                continue
            self.g.remove_edge(old_id, child_id, key=key)
            self.add_relationship(Relationship(
                type=rel.type, person_a=new_id, person_b=child_id,
                confidence=rel.confidence, evidence=rel.evidence,
            ))
            moved = True
        still_a_parent = any(
            data["rel"].type == "parent-child"
            for data in self.g.get_edge_data(old_id, child_id, default={}).values()
        )
        if moved and not still_a_parent and self._parent_child_graph.has_edge(old_id, child_id):
            self._parent_child_graph.remove_edge(old_id, child_id)
        if moved and not self._parent_child_graph.has_edge(new_id, child_id):
            self._parent_child_graph.add_edge(new_id, child_id)
        return moved

    def _same_name_parent_candidates(
        self, person_id: str, variant_table: VariantTable,
    ) -> set[str]:
        """Parent ids recorded for this person or for a same-named identity
        whose birth data positively agrees with theirs.

        A duplicate under the same name can hold the parent edges the
        survivor is about to inherit (the father sheet's child row minted a
        separate identity while the son's own record carried the family).
        Reading those parent ids lets the death move see the father before
        the duplicate merge runs, without ever consulting a same-named
        identity whose birth data says it is a different generation."""
        person = self._people[person_id]
        key = person_identity_key(
            normalize_display_casing(person.primary_given),
            normalize_display_casing(person.primary_surname),
            variant_table,
        )
        parent_ids = set(self.parents_of(person_id))
        if not key.is_matchable:
            return parent_ids
        for other_id, other in self._people.items():
            if other_id == person_id:
                continue
            other_key = person_identity_key(
                normalize_display_casing(other.primary_given),
                normalize_display_casing(other.primary_surname),
                variant_table,
            )
            if (other_key.given, other_key.surname) != (key.given, key.surname):
                continue
            if not self._birth_data_compatible(person_id, other_id):
                continue
            parent_ids.update(self.parents_of(other_id))
        return parent_ids

    def _reassign_impossible_death_events(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Move a dated death event off a person whose recorded children
        were born after it, onto the parent whose origin the death remark
        matches.

        The Neu Arcis shape: the b.1844 son's identity received the b.1809
        father's 28 Dec 1864 death (a register row names only ``Peter``),
        while the son's own children continue to 1884. A death followed by
        a child born years later is impossible for one person; the parent's
        recorded origin (``Poland``) matching the death's stated place is the
        positive statement that the death belongs to that generation. When
        exactly one parent fits and that parent has no conflicting death of
        its own, the death data and its provenance move; otherwise the death
        is left where it is, on its own (already distinct) death-event
        identity."""
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if person_id not in self._people:
                continue
            person = self._people[person_id]
            death = parse_date(person.death_year)
            if death is None:
                continue
            child_years = [
                parsed.year
                for child_id in self.children_of(person_id)
                if (parsed := parse_date(self._people[child_id].birth_year)) is not None
            ]
            # The one-year posthumous allowance sanity.py already applies.
            if not any(year > death.year + 1 for year in child_years):
                continue
            if not person.death_place:
                continue
            candidates: list[str] = []
            for parent_id in self._same_name_parent_candidates(person_id, variant_table):
                parent = self._people[parent_id]
                if parent.sex == "F":
                    continue
                if not parent.birth_place:
                    continue
                if normalize_place(parent.birth_place) != normalize_place(person.death_place):
                    continue
                parent_death = parse_date(parent.death_year)
                if parent_death is not None and parent_death.year != death.year:
                    continue
                candidates.append(parent_id)
            if len(candidates) != 1:
                continue
            target_id = candidates[0]
            target = self._people[target_id]
            moved_fields = [
                field for field in ("death_year", "death_place", "death_context", "death_kind")
                if getattr(person, field) is not None
            ]
            for field in moved_fields:
                if getattr(target, field) is None:
                    setattr(target, field, getattr(person, field))
                setattr(person, field, None)
            for field in moved_fields:
                provenance = person.fact_provenance.pop(field, None)
                if provenance is not None and field not in target.fact_provenance:
                    target.fact_provenance[field] = provenance
            # Carry the death-year citation tally with the fact, so a later
            # plurality decision compares against the sources that stated it.
            person_tallies = self._date_tallies.get(person_id, {}).pop("death_year", None)
            if person_tallies:
                target_tallies = (
                    self._date_tallies.setdefault(target_id, {})
                    .setdefault("death_year", {})
                )
                for value, urls in person_tallies.items():
                    target_tallies.setdefault(value, set()).update(urls)
            # Move death-disagreement notes with the fact they describe.
            remaining = []
            for note in person.notes:
                if note.startswith("Sources disagree on death"):
                    if note not in target.notes:
                        target.notes.append(note)
                else:
                    remaining.append(note)
            person.notes = remaining
            self._record_consistency_change(
                changes, logger,
                action="reassign-death",
                reason="parent-origin-matches-death-remark",
                person_id=person_id,
                related_ids=(target_id,),
                birth_year=person.birth_year,
                death_year=str(death.year),
            )

    def _identity_groups(self, variant_table: VariantTable) -> list[list[str]]:
        """People grouped by their canonical matchable name key, in
        deterministic id order; singleton groups omitted. This is the same
        ``person_identity_key`` vocabulary every identity decision uses."""
        groups: dict[tuple[str, str], list[str]] = {}
        for person_id, person in self._people.items():
            key = person_identity_key(
                normalize_display_casing(person.primary_given),
                normalize_display_casing(person.primary_surname),
                variant_table,
            )
            if not key.is_matchable:
                continue
            groups.setdefault((key.given, key.surname), []).append(person_id)
        return [
            sorted(ids, key=lambda pid: int(pid[1:]))
            for ids in groups.values() if len(ids) > 1
        ]

    def _identity_fact_score(self, person_id: str) -> int:
        person = self._people[person_id]
        return sum(
            1 for value in (
                person.birth_year, person.birth_place, person.death_year,
                person.death_place, person.death_context,
            ) if value
        )

    def _edge_count(self, person_id: str) -> int:
        return sum(
            1 for rel in self.relationships()
            if rel.person_a == person_id or rel.person_b == person_id
        )

    @staticmethod
    def _has_vital_facts(person: Person) -> bool:
        return bool(
            person.birth_year or person.birth_place or person.death_year
            or person.death_place or person.death_context
        )

    def _has_no_vital_facts(self, person_id: str) -> bool:
        return not self._has_vital_facts(self._people[person_id])

    def _has_family_structure(self, person_id: str) -> bool:
        return bool(self.spouses_of(person_id) or self.children_of(person_id))

    def _shares_family_neighbor(self, a_id: str, b_id: str) -> bool:
        return bool(
            set(self.spouses_of(a_id)) & set(self.spouses_of(b_id))
            or set(self.children_of(a_id)) & set(self.children_of(b_id))
        )

    def _birth_data_compatible(self, a_id: str, b_id: str) -> bool:
        """Do two identities state the same birth data where both state
        any? A missing side is compatible; a stated pair must agree under the
        machinery's own comparisons (parsed components / normalize_place)."""
        a, b = self._people[a_id], self._people[b_id]
        if a.birth_year and b.birth_year:
            left, right = parse_date(a.birth_year), parse_date(b.birth_year)
            if left is not None and right is not None:
                if not _date_components_agree(left, right, ("year", "month", "day")):
                    return False
            elif _extract_year(a.birth_year) != _extract_year(b.birth_year):
                return False
        if a.birth_place and b.birth_place:
            if normalize_place(a.birth_place) != normalize_place(b.birth_place):
                return False
        return True

    def _death_data_compatible(self, a_id: str, b_id: str) -> bool:
        """Two identities may be one person only when they do not state two
        different dated death events (the R099 split signal). A missing side
        is compatible."""
        a, b = self._people[a_id], self._people[b_id]
        if a.death_year and b.death_year and _distinct_dated_death_events(
            a.death_year, b.death_year
        ):
            return False
        if a.death_place and b.death_place:
            if normalize_place(a.death_place) != normalize_place(b.death_place):
                return False
        return True

    def _duplicate_merge_allowed(
        self, keeper_id: str, duplicate_id: str, group_ids: list[str],
    ) -> bool:
        """Would merging these two same-named identities be a conservative
        duplicate collapse rather than a guess between two real people?

        Required: no direct relationship edge between them (a parent, spouse
        or sibling of the same name is a different person, not a
        duplicate), compatible birth/death data, identical parent sets, and
        at least one positive anchor (stated vital data, a non-empty parent
        pair, or a shared spouse/child). The duplicate must additionally be
        redundant: hollow (no vital facts), a restatement with no family
        structure while the keeper has one, or sharing a spouse/child with
        the keeper. With no parent pair and no shared relative, a hollow
        duplicate is only collapsed when the name has a single data-bearing
        identity -- otherwise the choice between real people would be a
        guess (INV-02)."""
        if keeper_id == duplicate_id:
            return False
        if self.relation_types_between(keeper_id, duplicate_id):
            return False
        if not self._birth_data_compatible(keeper_id, duplicate_id):
            return False
        if not self._death_data_compatible(keeper_id, duplicate_id):
            return False
        keeper_parents = set(self.parents_of(keeper_id))
        duplicate_parents = set(self.parents_of(duplicate_id))
        # An empty parent set is missing data, not a conflicting statement;
        # two non-empty sets must agree exactly, except that a hollow
        # restatement may carry only a subset of the survivor's parents
        # (e.g. the death row's child candidate saw only the father side).
        if keeper_parents and duplicate_parents and keeper_parents != duplicate_parents:
            if not (keeper_parents <= duplicate_parents or duplicate_parents <= keeper_parents):
                return False
            if not (self._has_no_vital_facts(keeper_id) or self._has_no_vital_facts(duplicate_id)):
                return False
        parents = keeper_parents | duplicate_parents
        shares_neighbor = self._shares_family_neighbor(keeper_id, duplicate_id)
        has_anchor = (
            self._has_vital_facts(self._people[keeper_id])
            or self._has_vital_facts(self._people[duplicate_id])
            or bool(parents)
            or shares_neighbor
        )
        if not has_anchor:
            return False
        if not parents and not shares_neighbor:
            data_bearing = [pid for pid in group_ids if self._has_vital_facts(self._people[pid])]
            if len(data_bearing) > 1:
                # A bare same-name node beside two data-bearing people is not
                # enough evidence to pick which one it restates.
                return False
        redundant = (
            self._has_no_vital_facts(keeper_id)
            or self._has_no_vital_facts(duplicate_id)
            or (not self._has_family_structure(duplicate_id) and self._has_family_structure(keeper_id))
            or (not self._has_family_structure(keeper_id) and self._has_family_structure(duplicate_id))
            or shares_neighbor
        )
        return redundant

    def _merge_duplicate_identities(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Collapse the duplicate same-named nodes the family rules prove are
        one person (see ``_duplicate_merge_allowed``), preserving the keeper
        with the most independent facts."""
        for group_ids in self._identity_groups(variant_table):
            while True:
                present = [pid for pid in group_ids if pid in self._people]
                if len(present) < 2:
                    break
                best: tuple[tuple[int, int, int], str, str] | None = None
                for index, first_id in enumerate(present):
                    for second_id in present[index + 1:]:
                        if not self._duplicate_merge_allowed(
                            first_id, second_id, present,
                        ):
                            continue
                        keeper_id = max(
                            (first_id, second_id),
                            key=lambda pid: (
                                self._identity_fact_score(pid),
                                self._edge_count(pid),
                                -int(pid[1:]),
                            ),
                        )
                        duplicate_id = (
                            second_id if keeper_id == first_id else first_id
                        )
                        score = (
                            self._identity_fact_score(keeper_id),
                            self._edge_count(keeper_id),
                            -int(duplicate_id[1:]),
                        )
                        if best is None or score > best[0]:
                            best = (score, keeper_id, duplicate_id)
                if best is None:
                    break
                _, keeper_id, duplicate_id = best
                self._merge_identity(
                    keeper_id, duplicate_id, "duplicate-identity", changes, logger,
                )

    def _merge_identity(
        self, keeper_id: str, duplicate_id: str, reason: str,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Merge ``duplicate_id`` into ``keeper_id``: move its spouse,
        sibling and parent-child edges (dropping exact duplicates and any
        edge that would become a self-loop), move its recorded marriages and
        provenance, fill the keeper's missing facts, re-point its identity-
        index keys and remove the duplicate node.

        D085: this is the one post-construction _identity_index writer. It
        re-points (never silently drops) every key that named the duplicate,
        so a later mention still resolves to the surviving identity, and it
        bumps both identity_version and topology_version. Bumps the topology
        counter once for the edge set and the identity counter once for the
        index re-point; add_relationship's own per-edge bump is harmless."""
        keeper = self._people[keeper_id]
        duplicate = self._people[duplicate_id]

        moved_edges: list[Relationship] = []
        for rel in list(self.relationships()):
            if rel.type == "parent-child":
                if rel.person_b == duplicate_id:
                    new_a, new_b = rel.person_a, keeper_id
                elif rel.person_a == duplicate_id:
                    new_a, new_b = keeper_id, rel.person_b
                else:
                    continue
            else:
                if rel.person_a == duplicate_id:
                    new_a, new_b = keeper_id, rel.person_b
                elif rel.person_b == duplicate_id:
                    new_a, new_b = rel.person_a, keeper_id
                else:
                    continue
            if new_a == new_b:
                continue
            if rel.type in ("spouse", "sibling"):
                new_a, new_b = _symmetric_endpoint_order(new_a, new_b)
            moved_edges.append(Relationship(
                type=rel.type, person_a=new_a, person_b=new_b,
                confidence=rel.confidence, evidence=rel.evidence,
            ))

        # Move recorded marriages and their provenance onto the keeper.
        for key in list(self._marriages):
            if duplicate_id not in key:
                continue
            other = next(pid for pid in key if pid != duplicate_id)
            year, place = self._marriages.pop(key)
            new_key = frozenset({keeper_id, other})
            if new_key in self._marriages:
                existing_year, existing_place = self._marriages[new_key]
                self._marriages[new_key] = (existing_year or year, existing_place or place)
            else:
                self._marriages[new_key] = (year, place)
            if key in self._marriage_provenance:
                provenance = self._marriage_provenance.pop(key)
                target = self._marriage_provenance.setdefault(new_key, {})
                for field_name, source in provenance.items():
                    target.setdefault(field_name, source)

        # Remove the duplicate's edges and node before re-adding moved edges,
        # so a new edge cannot be confused with one of its own old copies.
        self.g.remove_node(duplicate_id)
        if self._parent_child_graph.has_node(duplicate_id):
            self._parent_child_graph.remove_node(duplicate_id)

        # Fill gaps on the keeper from the duplicate.
        for field in (
            "birth_year", "birth_place", "death_year", "death_place",
            "death_context", "death_kind", "sex",
        ):
            if getattr(keeper, field) is None and getattr(duplicate, field) is not None:
                setattr(keeper, field, getattr(duplicate, field))
        for field in (
            "birth_year", "birth_place", "death_year", "death_place",
            "death_context", "sex",
        ):
            if field not in keeper.fact_provenance and field in duplicate.fact_provenance:
                keeper.fact_provenance[field] = duplicate.fact_provenance[field]
        for note in duplicate.notes:
            if note not in keeper.notes:
                keeper.notes.append(note)
        for source in duplicate.sources:
            if source not in keeper.sources:
                keeper.sources.append(source)
        keeper.given_names |= duplicate.given_names
        keeper.surnames |= duplicate.surnames
        keeper.depth_discovered = min(keeper.depth_discovered, duplicate.depth_discovered)

        duplicate_tallies = self._date_tallies.pop(duplicate_id, None)
        if duplicate_tallies:
            keeper_tallies = self._date_tallies.setdefault(keeper_id, {})
            for field_name, values in duplicate_tallies.items():
                field_tallies = keeper_tallies.setdefault(field_name, {})
                for value, urls in values.items():
                    field_tallies.setdefault(value, set()).update(urls)

        if keeper_id not in self._generation and duplicate_id in self._generation:
            self._generation[keeper_id] = self._generation[duplicate_id]
        self._generation.pop(duplicate_id, None)
        if duplicate_id in self._phase2_descendants:
            self._phase2_descendants.discard(duplicate_id)
            self._phase2_descendants.add(keeper_id)
        if duplicate_id in self.direct_ancestors:
            self.direct_ancestors.discard(duplicate_id)
            self.direct_ancestors.add(keeper_id)

        del self._people[duplicate_id]
        # Consolidate the identity index: the duplicate's keys are removed and
        # the survivor keeps exactly ONE key, preferring the canonical default
        # (unsuffixed) key when either side had one. One canonical index entry
        # per Person is the invariant a name-scoped census (and a later
        # ``existing_identities`` read) relies on; the pass runs after the last
        # document, so no in-run resolution needs the removed spellings.
        duplicate_keys = [
            key for key, person_id in self._identity_index.items()
            if person_id == duplicate_id
        ]
        keeper_keys = [
            key for key, person_id in self._identity_index.items()
            if person_id == keeper_id
        ]
        for key in duplicate_keys:
            self._identity_index.pop(key, None)
        candidate_keys = keeper_keys + duplicate_keys
        chosen_key = next(
            (key for key in candidate_keys if key[2] is None),
            candidate_keys[0] if candidate_keys else None,
        )
        for key in keeper_keys:
            if key != chosen_key:
                self._identity_index.pop(key, None)
        if chosen_key is not None:
            self._identity_index[chosen_key] = keeper_id
        self._identity_version += 1
        self._topology_version += 1

        for rel in moved_edges:
            if rel.type == "parent-child":
                if self.would_create_cycle(rel.person_a, rel.person_b):
                    continue
                if self.would_exceed_max_parents(rel.person_b, rel.person_a):
                    continue
            else:
                if self.relation_types_between(rel.person_a, rel.person_b) - {rel.type}:
                    continue
            self.add_relationship(rel)

        self._record_consistency_change(
            changes, logger,
            action="merge-identity",
            reason=reason,
            person_id=keeper_id,
            related_ids=(duplicate_id,),
            birth_year=keeper.birth_year,
            death_year=keeper.death_year,
        )

    def _link_child_birth_death_records(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Link a child's separate birth and death records when they are the
        same person: same canonical name, the death falls after the birth
        inside ``MAX_CHILD_EVENT_LINK_YEARS``, the parent pair agrees, and
        exactly one death identity matches. Two death identities with
        different years, or an ambiguous match, stay separate -- the R099
        two-distinct-death-events signal is never overridden here."""
        for group_ids in self._identity_groups(variant_table):
            present = [pid for pid in group_ids if pid in self._people]
            births = [
                pid for pid in present
                if self._people[pid].birth_year and not self._people[pid].death_year
            ]
            deaths = [
                pid for pid in present
                if self._people[pid].death_year
                and not self._people[pid].birth_year
                and not self._people[pid].birth_place
            ]
            for birth_id in births:
                if birth_id not in self._people:
                    continue
                birth = parse_date(self._people[birth_id].birth_year)
                if birth is None:
                    continue
                matches: list[str] = []
                for death_id in deaths:
                    if death_id not in self._people:
                        continue
                    death = parse_date(self._people[death_id].death_year)
                    if death is None:
                        continue
                    if not (birth.year < death.year <= birth.year + MAX_CHILD_EVENT_LINK_YEARS):
                        continue
                    if set(self.parents_of(birth_id)) != set(self.parents_of(death_id)):
                        continue
                    matches.append(death_id)
                if len(matches) != 1:
                    continue
                death_id = matches[0]
                self._merge_identity(
                    birth_id, death_id, "child-birth-death-linked", changes, logger,
                )

    def _withhold_impossible_parent_child_edges(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Re-run the chronological parent-child check after the moves and
        reject any edge the parent's now-corrected death makes impossible.

        INV-03 shape: ``withhold_relationship`` removes the edge, keeps both
        Person nodes, and notes the reason on both. Only the death-versus-
        birth arithmetic (and a self-edge, which a bad merge can leave) is
        acted on; the ordinary structural checks already ran when the edge
        was first added."""
        seen: set[tuple[str, str]] = set()
        for rel in list(self.relationships()):
            if rel.type != "parent-child":
                continue
            parent_id, child_id = rel.person_a, rel.person_b
            if (parent_id, child_id) in seen:
                continue
            seen.add((parent_id, child_id))
            if parent_id not in self._people or child_id not in self._people:
                continue
            parent = self._people[parent_id]
            child = self._people[child_id]
            violation = check_parent_child(parent, child)
            if violation is None and parent_id != child_id:
                continue
            reason = violation.reason if violation is not None else "person is their own parent"
            note = (
                f"Family consistency pass withheld the parent-child edge to "
                f"{child.display_name()}: {reason} -- verify against the source documents."
            )
            removed = self.withhold_relationship(
                parent_id, child_id, "parent-child", note,
            )
            if removed:
                self._record_consistency_change(
                    changes, logger,
                    action="withhold-edge",
                    reason="parent-death-before-child-birth",
                    person_id=child_id,
                    related_ids=(parent_id,),
                    birth_year=child.birth_year,
                    death_year=parent.death_year,
                )

    def flag_multiple_spouses(self) -> None:
        """Add a stable 'Linked to N spouses (names) -- verify ...' note
        to every person still linked to >=2 spouses.

        After split_fused_spouses has separated the conflicting clusters,
        a person with >=2 remaining spouses is the *legitimate* remarriage
        case -- one real person who married more than once (or a person
        whose spouses all carry no birth year, so no conflict was
        detectable). That person is not split, but the human reviewer
        must still see that multiple spouses exist and judge them, which
        this note makes visible in every export. The note is deduped by
        the 'Linked to ' prefix, so a re-run replaces the old note rather
        than stacking a second one (idempotent)."""
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            spouse_ids = self.spouses_of(person_id)
            if len(spouse_ids) < 2:
                continue
            names = sorted(self._people[s].display_name() for s in spouse_ids)
            note = (
                f"Linked to {len(spouse_ids)} spouses ({', '.join(names)}) -- verify "
                "these are distinct marriages of one person, not two same-named people "
                "fused into one."
            )
            person = self._people[person_id]
            person.notes = [n for n in person.notes if not n.startswith("Linked to ")]
            person.notes.append(note)


def _spouse_years_conflict(a: str | None, b: str | None) -> bool:
    """Do two spouses' birth years conflict? Two years more than
    CONFLICTING_YEAR_GAP_THRESHOLD apart are more likely two different
    same-named people, each married to a different-generation spouse,
    than one person's two spouses (INV-02's fused-spouse signal, see
    split_fused_spouses). A missing or unparseable year is no evidence of
    anything and conflicts with nothing -- the remarriage case, where one
    spouse's birth data simply never made it into the graph."""
    year_a = _extract_year(a)
    year_b = _extract_year(b)
    if year_a is None or year_b is None:
        return False
    return abs(year_a - year_b) > CONFLICTING_YEAR_GAP_THRESHOLD


def _windows_overlap(a: tuple[int, int], b: tuple[int, int]) -> bool:
    """Do two inclusive year windows intersect? Used by the
    spouse-childbearing consistency rule (M042/S05): interleaving dated
    children mean the two unions cannot be one person's two marriages."""
    return a[0] <= b[1] and b[0] <= a[1]


def _cluster_spouses_by_birth(graph: "PersonGraph", spouse_ids: list[str]) -> list[list[str]]:
    """Partition ``spouse_ids`` into conflict-free clusters by birth
    year, preserving input order and putting the first cluster first.

    Greedy, in the given order: each spouse joins the first cluster none
    of whose members' birth years conflict with its own (a no-year
    spouse conflicts with nothing and so lands in the first compatible
    cluster); a spouse that conflicts with every existing cluster starts
    a new one. The first cluster is therefore the one the original
    identity keeps under split_fused_spouses, and a no-year spouse stays
    with it -- the remarriage case must not be split. The caller passes
    spouse ids already in deterministic order (spouses_of), so the
    partition itself is deterministic."""
    clusters: list[list[str]] = []
    for spouse_id in spouse_ids:
        spouse_year = graph._people[spouse_id].birth_year
        for cluster in clusters:
            if not any(
                _spouse_years_conflict(spouse_year, graph._people[m].birth_year)
                for m in cluster
            ):
                cluster.append(spouse_id)
                break
        else:
            clusters.append([spouse_id])
    return clusters
