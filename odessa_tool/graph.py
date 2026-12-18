"""The in-memory family graph: people, relationships, and family-group
derivation for GEDCOM export.

Backed by ``networkx.MultiDiGraph`` so multiple independent pieces of
evidence for the same relationship pair can coexist as separate edges
(each with its own confidence/source), rather than collapsing them. This
is also the object exported wholesale as GraphML/DOT/PNG -- the "graph of
all data" deliverable, distinct from the (confidence-gated) GEDCOM file.
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections import deque
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import Iterable, Literal

import networkx as nx

from . import person_identity
from .models import (
    STATEMENT_FIELDS,
    DeathContext,
    Evidence,
    FactSource,
    FactStatement,
    FamilyGroup,
    ParentStatement,
    Person,
    RelationCandidate,
    Relationship,
    RelationType,
    stated_name_parts,
)

Lineage = Literal["self", "ancestor", "descendant", "collateral", "unconnected"]
from .normalization import (
    PersonKey,
    VariantTable,
    canonical_place,
    load_variant_table,
    normalize_display_casing,
    normalize_name,
    normalize_place,
    person_identity_key,
)
from .sanity import (
    MAX_FATHER_CHILD_GAP_YEARS,
    MAX_LIFESPAN_YEARS,
    MAX_MOTHER_CHILD_GAP_YEARS,
    MAX_POSTHUMOUS_BIRTH_YEARS,
    MIN_MARRIAGE_AGE_YEARS,
    MIN_PARENT_CHILD_GAP_YEARS,
    check_birth_after_children,
    check_parent_child,
    death_date_precedes_birth_date,
    parse_date,
)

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


@lru_cache(maxsize=1)
def _shipped_variant_table() -> VariantTable:
    """The shipped variant table, read once per process.

    ``_duplicate_merge_allowed`` accepts an explicit table from the crawl (the
    only production caller); a direct test call that omits it still reads the
    same curated spelling authority rather than silently falling back to a
    narrower rule. Cached here so a per-pair predicate never re-reads the JSON.
    """
    return load_variant_table()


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

# M075/S02 (docs/open_tasks.md section 86 item 1): one person can be recorded
# one year apart at the SAME day and month and with the SAME recorded spouse
# (the measured shape: a grandson on his own sheet and again on his father's
# children list). A year-boundary transcription is narrower than the ordinary
# within-threshold year gap: only a single-year difference qualifies, and only
# when the day, the month and a recorded spouse also agree. A wider gap stays
# the M060/S05 refusal.
MAX_CROSS_YEAR_DAY_MONTH_DELTA = 1

# The review note a cross-year same-day/month/shared-spouse merge leaves on
# the surviving identity. It names field LABELS only (never a stated value),
# matching the other identity notes; the losing year itself survives on the
# person as a non-winning statement (M065/S01, D195).
_CROSS_YEAR_MERGE_NOTE = (
    "Identity merged across a one-year birth-date discrepancy with the same "
    "day and month and a recorded shared spouse; the other stated year is "
    "kept as a non-winning statement -- verify this merge is correct."
)

# The vital facts identity decisions compare, with the label a note or ledger
# may name (never the stated value). One ordered tuple so ``_has_vital_facts``,
# the agreeing-subset test (``_states_only_agreed_vital_facts``) and the
# withheld-restatement note cannot drift apart on what counts as a vital fact.
_VITAL_FIELD_LABELS: tuple[tuple[str, str], ...] = (
    ("birth_year", "birth year"),
    ("birth_place", "birth place"),
    ("death_year", "death year"),
    ("death_place", "death place"),
    ("death_context", "death context"),
)

# A child's birth and death records may be linked when the death falls
# inside this many years of the birth. The point is a record pair that
# describes one child (the common infant/short-childhood death the register
# corpus records separately), not an adult whose two records merely share a
# name -- an adult's death record is usually decades away from the birth and
# is left as its own identity for a human to merge.
MAX_CHILD_EVENT_LINK_YEARS = 18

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


def _windows_share_more_than_one_year(left: list[int], right: list[int]) -> bool:
    """Do two sorted childbearing windows share two or more calendar years?

    ``left``/``right`` are sorted stated birth years (at least two each; the
    caller enforces the union-level minimum). A window pair that does not
    overlap yields a non-positive count and is never concurrent. Mirrors the
    M061/S01 census's ``_windows_share_more_than_one_year``."""
    return min(left[-1], right[-1]) - max(left[0], right[0]) + 1 >= 2


def _windows_have_interleaved_births(left: list[int], right: list[int]) -> bool:
    """Does a birth in one window fall strictly inside the other window?

    Interleaved births are the strongest structural statement available: the
    source records one father having children by both mothers in alternating
    order. The strict inequalities keep a shared boundary year out -- that is
    the remarriage guard, not concurrency. Mirrors the census's
    ``_has_interleaved_births``."""
    return any(right[0] < year < right[-1] for year in left) or any(
        left[0] < year < left[-1] for year in right
    )


def _windows_are_concurrent(left: list[int], right: list[int]) -> bool:
    """The documented concurrent-union predicate: more than one shared year,
    or at least one interleaved birth. Adjacent (or boundary-touching)
    windows refuse -- that is an ordinary remarriage."""
    return _windows_share_more_than_one_year(
        left, right
    ) or _windows_have_interleaved_births(left, right)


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

_YEAR_RE = re.compile(r"(\d{3,4})")

logger = logging.getLogger(__name__)


def _extract_year(text: str | None) -> int | None:
    if not text:
        return None
    m = _YEAR_RE.search(text)
    return int(m.group(1)) if m else None


def _stated_death_years(person: "Person") -> set[int]:
    """The distinct death years the person's own statements record.

    Unparseable or missing values are silence and contribute nothing -- the
    same silence-not-contradiction rule every chronological check follows.
    """
    return {
        year
        for statement in person.statements_for("death_year")
        if (year := _extract_year(statement.value_text())) is not None
    }


def _contested_death_could_spare_child(parent: "Person", child: "Person") -> bool:
    """Whether the parent's contested death years leave a reading under
    which ``child`` is not posthumous (M081/S02 refinement).

    Two documents can state different death years for one identity -- the
    Neu Arcis father carries both 1864 and 1973 -- and the merge keeps one of
    them as the derived ``death_year`` (the winner) while both remain as
    ``death_year`` statements (INV-02: never a silent merge). A chronological
    check that reads only the winner then rests on which value happened to
    win, so the post-crawl withhold pass must decline to act on the winner
    alone. But that excuse is only real when the contest could flip the
    verdict -- when at least one stated death year sits within the posthumous
    allowance of the child's birth. When EVERY stated death year precedes
    the child's birth by more than ``MAX_POSTHUMOUS_BIRTH_YEARS``, the child
    is impossible under every reading and the contest is irrelevant, so the
    edge is withheld like an uncontested early death.

    Returns False when the death is not contested or the child states no
    birth year (silence, not a contradiction), so callers fall through to
    the ordinary chronological check.
    """
    child_birth = parse_date(child.birth_year)
    if child_birth is None:
        return False
    years = _stated_death_years(parent)
    if len(years) < 2:
        return False
    return any(
        child_birth.year - year <= MAX_POSTHUMOUS_BIRTH_YEARS for year in years
    )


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


def _statement_identity_suffix(statements: frozenset[ParentStatement]) -> str:
    """A stable, year-free identity suffix for one complete parent-pair
    STATEMENT set (M068/S03).

    Before S03 a statement-differing split was keyed on the parents'
    canonical NAMES alone (``parents-<name1>-<name2>``), so two genuinely
    different same-named couples -- the same canonical parent names stated
    with different birth data -- collided on that suffix and folded into
    one identity. The roadmap's criterion #3 wants the split keyed on the
    whole statement, so this token is derived from the statement set
    itself.

    The token must never look like a birth year: ``_canonical_identity_suffix``
    reads the first 3-4 digit run of any suffix as a birth year
    (``_YEAR_RE``), so a numeric hash prefix or the stated years appended
    directly would make the split identity collide with a real year suffix
    (MEM1167). The digest is therefore re-encoded into lowercase letters
    only (``chr(97 + byte % 26)``), which both keeps ``_YEAR_RE`` from ever
    matching and leaves the canonical form (``normalize_name`` folds case
    and strips the hyphen) digit-free, so it can never be read as a birth
    year or a place. Serialization is the sorted statement values --
    given|surname|birth_year|birth_place, None as empty, fields and records
    separated by control characters that cannot appear in a canonical name
    or place -- so the encoding is deterministic across processes (no
    PYTHONHASHSEED dependence) and never compares None with an int (the
    parts are sorted as strings). Not reversible and never exported
    (INV-05): it is an internal identity-index key only."""
    parts = sorted(
        "\x1f".join((
            statement.given or "",
            statement.surname or "",
            "" if statement.birth_year is None else str(statement.birth_year),
            statement.birth_place or "",
        ))
        for statement in statements
    )
    digest = hashlib.sha256("\x1e".join(parts).encode("utf-8")).digest()
    return "statement-" + "".join(chr(97 + byte % 26) for byte in digest[:16])


# The token a composite split suffix starts with (M080/S01). Kept as a
# constant so the rejoin paths and the mint-side ledger line can recognise
# the form without re-deriving it from the digest.
_COMPOSITE_SUFFIX_PREFIX = "composite"


def _stated_identity_datums(
    birth_year: str | None,
    birth_place: str | None,
    death_year: str | None,
    death_place: str | None,
) -> list[tuple[str, str]]:
    """The canonical, stated vital datums of one fact, field-labelled.

    Each value goes through the machinery's own canonical form -- the same
    one ``_canonical_identity_suffix`` applies to a single-datum suffix: a
    year (``_extract_year``) or a normalized place (``normalize_place``).
    A datum that is absent or unparseable is omitted, never represented as
    an empty string, so the count of returned entries is the number of
    real datums the fact states. Field labels are kept because the
    composite digest must distinguish the same value in different fields
    (a death year equal to the birth year is not the same statement as two
    birth years). No comparison and no similarity measure is involved
    (INV-02)."""
    stated: list[tuple[str, str]] = []
    birth_year_value = _extract_year(birth_year)
    if birth_year_value is not None:
        stated.append(("birth_year", str(birth_year_value)))
    if birth_place:
        normalized_place = normalize_place(birth_place)
        if normalized_place:
            stated.append(("birth_place", normalized_place))
    death_year_value = _extract_year(death_year)
    if death_year_value is not None:
        stated.append(("death_year", str(death_year_value)))
    if death_place:
        normalized_death_place = normalize_place(death_place)
        if normalized_death_place:
            stated.append(("death_place", normalized_death_place))
    return stated


def _composite_identity_suffix(
    birth_year: str | None,
    birth_place: str | None,
    death_year: str | None,
    death_place: str | None,
) -> str | None:
    """A stable, year-free identity suffix derived from EVERY vital datum
    one fact states, or None when fewer than two datums are stated
    (M080/S01, the E5 seam).

    Before M080 ``resolve_identity_suffix`` fell back to the FIRST stated
    value (birth year, else birth place, else death year, else death
    place) as the split key. Two same-named people born in the same year
    but in different villages therefore collided on one year suffix --
    the Johann Mueller 17-FAMS conflation (E5). The composite key hashes
    the whole stated datum set instead, so both the birth place and the
    death data separate them.

    Only facts stating at least two datums get a composite key. A
    single-datum fact keeps the single-datum canonical suffix exactly as
    before (``_canonical_identity_suffix``): there is nothing extra to
    hash, and staying on the old form keeps every existing single-datum
    rejoin path byte-identical.

    The token must never look like a birth year: ``_canonical_identity_suffix``
    reads the first 3-4 digit run of any suffix as a birth year
    (``_YEAR_RE``), so the digest is re-encoded into lowercase letters
    only (``chr(97 + byte % 26)``), exactly as ``_statement_identity_suffix``
    does. The prefix is letters only too, and the canonical form
    (``normalize_place`` on a digit-free lowercase token) is a no-op, so
    the suffix the caller returns is the form the identity index stores.

    Serialization is field-label + canonical value for every stated datum
    in fixed field order, records separated by control characters that
    cannot appear in a normalized place or a year, so the encoding is
    deterministic across processes (no PYTHONHASHSEED dependence) and
    never compares missing data. Not reversible and never exported
    (INV-05): it is an internal identity-index key only."""
    stated = _stated_identity_datums(
        birth_year, birth_place, death_year, death_place,
    )
    if len(stated) < 2:
        return None
    payload = "\x1e".join(
        f"{label}\x1f{value}" for label, value in stated
    )
    digest = hashlib.sha256(payload.encode("utf-8")).digest()
    return _COMPOSITE_SUFFIX_PREFIX + "".join(
        chr(97 + byte % 26) for byte in digest[:16]
    )


def build_parent_statement(
    given: str,
    surname: str,
    birth_year: str | None,
    birth_place: str | None,
    variant_table: VariantTable,
) -> ParentStatement | None:
    """One parent cell of a record row as a comparable ``ParentStatement``
    (M068/S02), or None when its name cannot be matched at all.

    The name is canonicalized exactly as identity resolution canonicalizes
    it -- ``normalize_display_casing`` then ``person_identity_key`` (INV-02:
    the same variant-table vocabulary, no similarity measure) -- so the two
    sides of the guard's comparison are statement-vs-statement.  A name
    missing either part is not matchable (D-08) and yields None: the caller
    then treats that side as incomplete and the pre-M068 id-based path is
    kept exactly.

    The vital data is the ROW's statement, through the machinery's own
    extraction: the 3-4 digit year from any date text (``_extract_year``)
    and the normalized place (``normalize_place``, absent for an empty
    value).  Never a node's stored data -- that is what drifts when a
    parent node is later merged."""
    key = person_identity_key(
        normalize_display_casing(given), normalize_display_casing(surname),
        variant_table,
    )
    if not key.is_matchable:
        return None
    return ParentStatement(
        given=key.given,
        surname=key.surname,
        birth_year=_extract_year(birth_year) if birth_year else None,
        birth_place=normalize_place(birth_place) if birth_place else None,
    )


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


def _date_less_died_vs_dated_death(
    fact_death_context: DeathContext | None,
    fact_death_year: str | None,
    existing_death_context: DeathContext | None,
    existing_death_year: str | None,
) -> bool:
    """Does one side state a date-less 'died' and the other a dated death?

    A family-sheet child row that says only "died" (no date) is a terminal
    person -- died young, no recorded marriage or descendants -- while a
    dated death ("d. 1897 in Leipzig") anchors a different lifecycle. The
    two records are DISJOINT (the child states a birth, the adult states a
    dated death), so no field-level conflict can see them, and
    ``_distinct_dated_death_events`` only fires on TWO dated deaths at
    different years. Treating the date-less "died" as a death event that
    contradicts a dated death closes that gap without touching
    ``CONFLICTING_YEAR_GAP_THRESHOLD``.

    Both directions are checked because the crawl may ingest either record
    first. The signal is deliberately narrow: only ``kind == "died"`` (a
    disappearance -- ``kind == "missing"`` -- is not a death and must not
    split), only when the died remark states no year (a dated "died 1890"
    is a dated death, handled elsewhere), and only when the other side
    states a dated death. A dated death on one side and NO death signal on
    the other is silence, never evidence (an identity whose death year
    simply never made it into the graph must keep merging the fact).

    The caller gates the split on no positive birth agreement, so a shared
    birth datum still reads the pair as one person with a death-detail
    disagreement (the M047/S03 shape)."""
    fact_date_less_died = (
        fact_death_context is not None
        and fact_death_context.kind == "died"
        and fact_death_context.year is None
    )
    existing_date_less_died = (
        existing_death_context is not None
        and existing_death_context.kind == "died"
        and existing_death_context.year is None
    )
    fact_dated = _extract_year(fact_death_year) is not None
    existing_dated = _extract_year(existing_death_year) is not None
    return (fact_date_less_died and existing_dated) or (
        existing_date_less_died and fact_dated
    )


def _birth_death_lifespan_allows(birth, death) -> bool:
    """Does this dated birth/death pair sit inside the child-event link
    window ``_link_child_birth_death_records`` folds on?

    Cross-year: ``birth.year < death.year <= birth.year +
    MAX_CHILD_EVENT_LINK_YEARS``. Same calendar year (M081/S02): the death's
    day-resolution figure must be on or after the birth's, because a
    same-year death recorded before the birth is a lifespan data error, not a
    merge. Exact comparison only (INV-02)."""
    if birth.year == death.year:
        return death.approx_day_number() >= birth.approx_day_number()
    return birth.year < death.year <= birth.year + MAX_CHILD_EVENT_LINK_YEARS


def _birth_within_child_lifespan_of_death(
    birth_value: str | None, death_value: str | None,
) -> bool:
    """Does a birth year and a dated death year sit within a child
    lifespan (``birth < death <= birth + MAX_CHILD_EVENT_LINK_YEARS``)?
    A person who died that young cannot be the adult (grandparent/mother)
    the other record names, so the birth-stating fact and the dated-death
    default are two people -- the same window ``_link_child_birth_death_records``
    uses to merge them when the parents AGREE."""
    birth = _extract_year(birth_value)
    death = _extract_year(death_value)
    if birth is None or death is None:
        return False
    return birth < death <= birth + MAX_CHILD_EVENT_LINK_YEARS



def _fact_parents_agree_with_existing(
    graph: PersonGraph, existing_id: str,
    fact_parent_names: tuple[tuple[str, str], ...] | None,
    variant_table: VariantTable,
) -> bool:
    """Do the fact's stated parent names match the existing identity's
    recorded parents, both non-empty? A matching parent pair is positive
    evidence the 'died' child and the dated-death record are one person
    (the death-register shape the reviewer measured), so the died-vs-
    dated-death split must not fire. Missing parents on either side is
    silence, never agreement."""
    if not fact_parent_names:
        return False
    existing_parent_ids = graph.parents_of(existing_id)
    if not existing_parent_ids:
        return False
    fact_names = set()
    for given, surname in fact_parent_names:
        key = person_identity_key(
            normalize_display_casing(given),
            normalize_display_casing(surname),
            variant_table,
        )
        if key.is_matchable:
            fact_names.add((key.given, key.surname))
    existing_names = set()
    for pid in existing_parent_ids:
        parent = graph._people.get(pid)
        if parent is None:
            continue
        key = person_identity_key(
            normalize_display_casing(parent.primary_given),
            normalize_display_casing(parent.primary_surname),
            variant_table,
        )
        if key.is_matchable:
            existing_names.add((key.given, key.surname))
    return bool(fact_names and existing_names and fact_names == existing_names)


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
    death_year: str | None = None, death_place: str | None = None,
) -> bool:
    """Does a fact's stated data positively agree with what this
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
      real comparison between two stated values, never by missing data.

    Death datums take part when the caller passes them (M080/S01 T02).
    The composite split suffix (``_composite_identity_suffix``) encodes
    birth year, birth place, death year and death place together, so a
    variant whose death data contradicts the fact's is a different
    person even when the birth data happens to agree -- the predicate
    must compare every datum the composite key encodes, or two
    same-named same-birth-data people with materially different death
    data can never be told apart on this path. Call sites whose evidence
    records no death data (the spouse-edge repair) keep passing only the
    birth pair, byte-identical. The birth-anchored M047/S03 mint guard
    deliberately stays birth-only: a death disagreement on an identity
    whose name + birth data already agree is a reviewable note, never a
    split signal."""
    stated = False
    equal_pair = False
    for field_name, new_value, existing_value in (
        ("birth_year", birth_year, variant.birth_year),
        ("birth_place", birth_place, variant.birth_place),
        ("death_year", death_year, variant.death_year),
        ("death_place", death_place, variant.death_place),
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


def _fact_states_the_same_vitals(
    person: Person, birth_year: str | None, birth_place: str | None,
    death_year: str | None = None, death_place: str | None = None,
) -> bool:
    """Does this person state EXACTLY the fact's own data, field by
    field, for every pair both sides state?

    Stricter than ``_fact_positively_agrees_with_variant`` on purpose: that
    predicate tolerates a within-threshold year difference beside an equal
    place, which is right for rejoin routing but wrong for the M069/S01
    agreeing-suffix guard -- a document-local suffix that separates 1933 from
    1937 must not be dropped merely because both rows share a birth place.
    Here every both-stated pair must be equal under the machinery's own
    comparison (same extracted year, ``normalize_place``-equal place), and at
    least one pair must be stated. Missing data on either side is silence,
    never agreement. No new comparison, no edit distance (INV-02).

    Death datums take part when the caller passes them (M080/S01 T02), for
    the same reason ``_fact_positively_agrees_with_variant`` does: the
    composite split suffix encodes all four datums, so a composite-form
    exact rejoin must compare the death data too. Callers that pass only
    the birth pair (the extraction-suffix guard, the default-shadow guard)
    are byte-identical to before. Unlike the positively-agrees predicate
    this one never tolerates a difference -- exact equality is the whole
    point of the exact-suffix route -- which is why it, not the tolerant
    predicate, backs the composite-sibling recognition below."""
    stated = False
    for field_name, new_value, existing_value in (
        ("birth_year", birth_year, person.birth_year),
        ("birth_place", birth_place, person.birth_place),
        ("death_year", death_year, person.death_year),
        ("death_place", death_place, person.death_place),
    ):
        if not (new_value and existing_value):
            continue
        stated = True
        if field_name in ("birth_year", "death_year"):
            if _extract_year(existing_value) != _extract_year(new_value):
                return False
        elif normalize_place(existing_value) != normalize_place(new_value):
            return False
    return stated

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


def _candidate_name_row(candidate: RelationCandidate, stated_name_surname: str) -> str:
    """The candidate's row-isolated name text where its own row states every
    part of the name, else the block snippet (D030).

    A family-sheet row's name cells are columns, so the row spells the name
    with different spacing and order than the composed ``raw_name``; the
    test is token membership, not a raw substring.  A row that does not
    contain every part of the stated name (a spouse-remark mention quoting
    a different row) is not the row that states the name, so the block
    snippet is the honest citation instead.
    """
    row = candidate.birth_evidence_text
    row_tokens = set(normalize_name(row).split())
    name_tokens = normalize_name(stated_name_surname).split()
    if row and name_tokens and all(token in row_tokens for token in name_tokens):
        return row
    return candidate.evidence_snippet


def _mint_name_statements(relative: Person, candidate: RelationCandidate) -> None:
    """Record the name the candidate's own source states as two statements
    (M005/T001).

    ``name`` carries the given-name text and ``name_surname`` the full
    stated "given surname" text, both split from the candidate's own raw
    mention.  Both ride the one :class:`FactStatement` funnel, so the id is
    the content id of the ``(field, value, document)`` claim, the claim
    dedups per document, and the evidence is that document's own row
    (row-isolated where the row states the name, else the block snippet --
    D030).  A mention whose source states no document, no complete name, or
    no quotation mints nothing (N2/N4).
    """
    if not candidate.document_url:
        return
    given_name, full_name = stated_name_parts(candidate.raw_name)
    if not given_name or not full_name:
        return
    evidence_text = _candidate_name_row(candidate, full_name)
    if not evidence_text:
        return
    source = FactSource(candidate.document_url, evidence_text)
    for field_name, value in (
        ("name", given_name),
        ("name_surname", full_name),
    ):
        statement = relative._append_statement(
            field_name,
            value,
            document_url=candidate.document_url,
            evidence=(source,),
        )
        # First stated spelling supplies the derived read, exactly like the
        # vital kinds' first-set winner; every later spelling stays in the
        # statement store with its own citation.
        if relative.winner.get(field_name) is None:
            relative._set_winner(field_name, statement.statement_id)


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


def _fold_umlaut_surname(surname: str) -> str:
    """The census's only widening of the engine's surname key: the corpus
    writes a German umlaut both ways -- with an ``e`` after the ``u`` or
    without it -- so ``Gruenwald`` and ``Grunwald`` name one family.

    Deliberately mirrors ``scripts/report_identity_defects.py``'s
    ``_fold_umlaut_surname`` (``surname.replace("ue", "u")``) so the
    M063/S02 surname-harvest guard reads the same legitimate set its S01
    counter does. This is the only widening the guard applies; no edit
    distance, phonetic key or other similarity measure is used (INV-02).
    """
    return surname.replace("ue", "u")


class PersonGraph:
    def __init__(
        self,
        *,
        exact_suffix_identity_route: bool = True,
        source_less_mint_guard: bool = True,
        parent_statement_identity_guard: bool = True,
        agreeing_suffix_rejoin: bool = True,
        spouse_generation_conflict_guard: bool = True,
        ambiguous_parent_spouse_guard: bool = True,
        cross_row_family_guard: bool = True,
        atomic_row_attribution: bool = True,
        register_variant_dedup: bool = True,
        impossible_fact_withholding: bool = True,
    ) -> None:
        """``exact_suffix_identity_route`` is the M060/S03 routing rule's
        field rollback switch (see ``config.CrawlConfig``): with it True (the
        default) ``resolve_identity_suffix`` rejoins a fact that states its
        own birth data to an already-existing identity indexed under exactly
        that canonical suffix; with it False the pre-M060 default path is
        restored exactly -- the fact lands on the default identity.

        ``source_less_mint_guard`` is the M064/S03 mint guard's field rollback
        (see ``config.CrawlConfig``): with it True (the default) a fact that
        carries no source document cannot mint a competing identity -- the
        split is withheld and the fact routes to the existing default
        identity with an INV-03 note; with it False the pre-M064 minting is
        restored exactly (the source-less fact splits off its own node).

        ``parent_statement_identity_guard`` is the M068/S02 mint guard's
        field rollback (see ``config.CrawlConfig``): with it True (the
        default) ``resolve_child_identity_suffix_for_parent_conflict``
        compares the record's parent STATEMENTS (canonical names + the
        row's own stated birth data) when both sides state a complete pair,
        so a repeat mention that differs only by which duplicate parent
        node resolved mints no new identity; with it False the pre-M068
        D214 node-id comparison is restored exactly.

        ``agreeing_suffix_rejoin`` is the M069/S01 agreeing-suffix rejoin's
        field rollback (see ``config.CrawlConfig``): with it True (the
        default) a document-derived identity suffix (the within-document
        same-name split) is dropped when the unsuffixed DEFAULT identity
        already states positively agreeing birth data -- the suffix exists
        to keep two same-named rows of one document apart, not to mint a
        second node for a person the graph already holds. It also narrows
        ``resolve_identity_suffix``'s exact-suffix rejoin so an agreeing
        default is never shadowed by an already-minted split variant. With
        it False both behaviours are the pre-M069 ones exactly.

        ``spouse_generation_conflict_guard`` is the M069/S02 withhold guard's
        field rollback (see ``config.CrawlConfig``): with it True (the
        default) the crawl's marriage loop asks
        :meth:`spouse_generation_conflict` before recording a union and
        withholds one whose same-surname grooms stand in different
        generations within a year; with it False the loop records the union
        exactly as the pre-M069 crawl did. The predicate itself is always
        available -- the flag only decides whether the guard is applied.

        ``ambiguous_parent_spouse_guard`` is the M097/S01 (R188)
        ambiguous-parent-spouse withhold guard's field rollback (see
        ``config.CrawlConfig``): with it True (the default) a parent or
        spouse cell that carries no birth data of its own and whose row's
        own stated child data contradicts the identity the cell resolved to
        by shared name records no edge -- the crawl withholds the parent
        edge and the row's spouse pair, keeping both Person nodes with an
        INV-03 note; with it False the pre-M097 linking is restored exactly.
        The predicate lives in ``crawl.py``; this flag is the one setting
        both the record-time and the register mother-cell site read.

        ``cross_row_family_guard`` is the M097/S02 (R189) cross-row family
        grouping guard's field rollback (see ``config.CrawlConfig``): with it
        True (the default) ``families()`` may put two recorded parents of one
        child in the same inferred family only when the parent-child edges
        that name them were stated in the same source scope (one register row,
        or one family-sheet block) or the two people are already a recorded
        spouse pair. A father cell from one row and a mother cell from another
        are never paired merely because a child carries an edge from each;
        each row's own parent keeps its own family, both nodes and both edges
        surviving (INV-03). With it False the pre-M097 union of every recorded
        parent is restored exactly.

        ``atomic_row_attribution`` is the M097/S03 (R190) per-row attribution
        guard's field rollback (see ``config.CrawlConfig``): with it True (the
        default) the crawl refuses a parent-child edge whose row states no
        birth data for the child while the child identity is dated by a
        DIFFERENT row and the row names its parent only by name -- the birth
        date and the parent identities never come from different rows. The
        child keeps its date and an INV-03 note, both Person nodes stay, and
        no edge (and therefore no exported family) is recorded. With it False
        the pre-M097 linking of that mixed-row shape is restored exactly. The
        predicate lives in ``crawl.py``; this flag is the one setting the
        parent-child record-time site reads.

        ``register_variant_dedup`` is the M097/S04 (R191) parent-pair+birth
        identity key's field rollback (see ``config.CrawlConfig``): with it
        True (the default) a register row's child mention joins an identity
        already minted in this run whose recorded content is the same -- the
        same name key, the same FULL stated birth date, the same stated birth
        place and the same two stated parent names
        (``person_identity.register_variant_identity_key``). Two volumes
        transcribing one child then build ONE identity, so the child's family
        is never split into a full family plus a half family. With it False
        the pre-M097 routing is restored exactly: every mention mints (or
        joins) purely on its own document-local suffix. The key never merges
        on anything partial or merely similar -- a differing day, a differing
        place, a missing date component or a different parent pair all keep
        the two mentions apart (INV-02). The lookup lives in
        ``get_or_create_register_child``; the crawl's two child-mint sites
        call it.

        ``impossible_fact_withholding`` is the M097/S05 (R192) impossible-fact
        withholding's field rollback (see ``config.CrawlConfig``): with it True
        (the default) a stated death that provably is not this person's (a
        same-year death DATE before the birth DATE, or a death before a birth
        the person's own dated children prove false) and a stated birth that
        its own dated children prove false are withheld as FACTS while the
        person, the other facts and the surviving edges stay (INV-03). With it
        False the pre-M097 behaviour is restored exactly: the year-only
        death-before-birth withhold still runs, the birth-after-children
        retraction and the full-date death comparison do not, and a withheld
        parent-child edge does not protect a death fact the family passes
        would otherwise withhold.
        """
        self.exact_suffix_identity_route = exact_suffix_identity_route
        self.source_less_mint_guard = source_less_mint_guard
        self.parent_statement_identity_guard = parent_statement_identity_guard
        self.agreeing_suffix_rejoin = agreeing_suffix_rejoin
        self.spouse_generation_conflict_guard = spouse_generation_conflict_guard
        self.ambiguous_parent_spouse_guard = ambiguous_parent_spouse_guard
        self.cross_row_family_guard = cross_row_family_guard
        self.atomic_row_attribution = atomic_row_attribution
        self.register_variant_dedup = register_variant_dedup
        self.impossible_fact_withholding = impossible_fact_withholding
        # Parent-child edges a pass has WITHHELD (parent_id, child_id). A
        # withheld edge is not evidence the relationship is true, but its
        # disappearance must not be read as "this family is complete and all
        # of it follows the person's death" -- absence of evidence is not
        # evidence of absence. The death-before-family pass consults this
        # record so a withheld edge cannot suppress an otherwise-supported
        # death fact (M097/S05/R192). Re-adding the edge removes the record.
        self._withheld_parent_child_pairs: set[tuple[str, str]] = set()
        self.g = nx.MultiDiGraph()
        self._people: dict[str, Person] = {}
        self._identity_index: dict[tuple[str, str, str | None], str] = {}
        # Composite split suffixes currently registered in ``_identity_index``,
        # grouped by canonical (given, surname) (M080/S01 T02). The exact-
        # suffix rejoin must recognise a split identity minted under the
        # composite form (``_composite_identity_suffix``) even when the
        # repeat mention states only a subset of the datums the composite
        # encodes -- the per-name list keeps that lookup a dict get instead
        # of an identity-index scan on the no-conflict hot path. Written only
        # beside the two ``_identity_index`` write sites (new-person creation
        # and the post-crawl merge consolidation), never read by exporters.
        self._composite_suffixes: dict[tuple[str, str], list[str]] = {}
        # Name-independent source anchors (partially-named rows only):
        # anchor string -> person id. Purely additive beside
        # ``_identity_index`` -- a fact without an anchor never reads it, and
        # a non-matchable name still never enters the name index (D-08 /
        # INV-02). See ``get_or_create_person``.
        self._identity_anchor_index: dict[str, str] = {}
        # M097/S04 (R191): the parent-pair+birth key's mint-time bindings,
        # key digest -> person id (see ``get_or_create_register_child``).
        # Purely additive beside ``_identity_index``: a mention whose own
        # stated (name, full birth date, birth place, parent pair) matches a
        # binding joins that identity instead of minting a second one under
        # its document-local suffix. Deliberately NOT a second identity
        # index: it never answers a name lookup, only the exact-content
        # rejoin, and every entry is re-validated against ``_people`` and
        # ``_identity_index`` at read time -- so a post-crawl identity merge
        # (which removes the merged id and consolidates the survivor's index
        # key) cannot serve a stale binding, and no version counter needs a
        # bump for it (the same read-time-validated shape as
        # ``_identity_anchor_index``). A digest is opaque, so this map can
        # never leak a name or a date into a log line (INV-05).
        self._register_variant_index: dict[str, str] = {}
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
        # merge_person_attrs / the date tallies need no
        # bump: no topology, no index change, and person_identity_key is a
        # pure function of the raw name. record_marriage bumps neither of
        # these -- it changes no node and no edge -- but it does bump
        # ``_marriage_version`` below, which keys the marriage-year
        # projection. Direct mutation of self.g /
        # _parent_child_graph / _identity_index outside the public methods
        # voids both memos silently.
        self._identity_version: int = 0
        self._topology_version: int = 0
        # A per-version index of the family edges (person -> spouse ids,
        # person -> child ids), built lazily by ``_family_index`` when
        # ``_family_index_version`` falls behind ``_topology_version``.
        # ``spouses_of``/``children_of`` scan every relationship, which is
        # fine for one call and quadratic for a pass that asks once per
        # person; the post-crawl consistency pass asks many times. Keyed on
        # the topology counter for the same D085 reason the lineage sets
        # are: every edge mutation bumps it, so a stale index can never be
        # served.
        self._family_index_version: int | None = None
        self._family_spouses: dict[str, list[str]] = {}
        self._family_children: dict[str, list[str]] = {}
        self._family_parents: dict[str, list[str]] = {}
        # M073/S01: person -> number of incident relationship ROWS (every
        # type, parallel evidence rows counted separately), built in the same
        # lazy pass as the family index and keyed on the same counter. The
        # duplicate-merge keeper tie-break asks for one person's edge count
        # inside a nested same-name-pair loop, where the old per-call
        # ``relationships()`` scan made the pass O(pairs x edges). Built from
        # the raw edge walk, so it counts ROWS exactly like ``_edge_count``
        # always has -- it is a count of evidence, not of distinct relatives,
        # and the keeper choice depends on that distinction staying put.
        self._family_edge_counts: dict[str, int] = {}
        # M073/S02: person -> [recorded marriage year, ...] (one entry per
        # recorded union endpoint, ``None`` when that union states no year),
        # rebuilt lazily by ``_recorded_marriage_years_by_person`` when
        # ``_marriage_years_version`` falls behind ``_marriage_version``.
        # The post-crawl passes project a person's dated family events once
        # per candidate (``_dated_family_event_years`` and its two siblings),
        # and building this map inside each of those calls made the pass
        # O(candidates x marriages). It needs its OWN counter, not
        # ``_topology_version``: ``record_marriage`` changes no edge (called
        # during the crawl, before any topology bump) and ``_move_marriage``
        # re-keys a union before its caller bumps topology, so a
        # topology-keyed memo could serve a stale key set in between. Every
        # ``_marriages`` mutation bumps ``_marriage_version`` -- the same
        # D085 rule the family/lineage indexes follow, applied to the one
        # projection that is not derived from edges.
        self._marriage_version: int = 0
        self._marriage_years_version: int | None = None
        self._marriage_years_by_person: dict[str, list[int | None]] = {}
        # M073/S02: person -> [recorded marriage year, ...] (one entry per
        # recorded union endpoint, ``None`` when that union states no year),
        # rebuilt lazily by ``_recorded_marriage_years_by_person`` when
        # ``_marriage_years_version`` falls behind ``_marriage_version``.
        # The post-crawl passes project a person's dated family events once
        # per candidate (``_dated_family_event_years`` and its two siblings),
        # and building this map inside each of those calls made the pass
        # O(candidates x marriages). It needs its OWN counter, not
        # ``_topology_version``: ``record_marriage`` changes no edge (called
        # during the crawl, before any topology bump) and ``_move_marriage``
        # re-keys a union before its caller bumps topology, so a
        # topology-keyed memo could serve a stale key set in between. Every
        # ``_marriages`` mutation bumps ``_marriage_version`` -- the same
        # D085 rule the family/lineage indexes follow, applied to the one
        # projection that is not derived from edges.
        self._marriage_version: int = 0
        self._marriage_years_version: int | None = None
        self._marriage_years_by_person: dict[str, list[int | None]] = {}
        # M081/S03: parent-child claims the crawl refused only because the
        # parent's currently recorded death precedes the child's birth. The
        # refusal depends on document order, so the exact edge is kept here
        # for the post-crawl retraction to reconsider once every stated
        # child is known. Consumed by reconcile_family_consistency; never
        # consulted by a lineage/kinship/export projection.
        self._deferred_parent_child_claims: list[DeferredParentChildClaim] = []
        # Fix 2/A': parent-cell sex claims recorded by the crawl's parent-
        # child loop. A register/family-sheet row labels the parent's sex via
        # its column (D-14), but that statement can be lost when the parent
        # identity is split off after it merged. The claim is applied by
        # reconcile_family_consistency AFTER the parent-cell shift repair
        # (sub-pass 5c), only where the parent is still unsexed -- so it can
        # never re-introduce a shifted cell's wrong label nor guess a sex the
        # repair deliberately left ambiguous. The claim carries the row's
        # FactSource so the applied sex keeps its citation (R015/R016)
        # rather than exporting as a source-less value. Consumed by
        # reconcile_family_consistency; never consulted by a
        # lineage/kinship/export projection.
        self._parent_cell_sex_claims: list[tuple[str, str, FactSource]] = []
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
        identity_suffix: str | None = None, identity_anchor: str | None = None,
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
        #
        # A non-matchable identity can still be *identified* -- not by its
        # name, but by the name-independent source anchor its own row
        # carries (docs/open_tasks.md section 12's reopening condition: a
        # film number / register line / family-sheet row). That is the one
        # thing the anchor index does: the SAME source row's facts (its own
        # person mention and the parent-child edges it emits) resolve to one
        # Person, while two different placeholder rows keep two nodes. The
        # anchor index is never consulted for a fact without an anchor, so
        # pre-existing identity behaviour is byte-identical.
        anchor_id = self._identity_anchor_index.get(identity_anchor) if identity_anchor else None
        if anchor_id is not None:
            person = self._people[anchor_id]
            person.given_names.add(given)
            person.surnames.add(surname)
            person.depth_discovered = min(person.depth_discovered, depth)
            return person

        if key.is_matchable:
            existing_id = self._identity_index.get(index_key)
            if existing_id:
                person = self._people[existing_id]
                person.given_names.add(given)
                person.surnames.add(surname)
                person.depth_discovered = min(person.depth_discovered, depth)
                # A caller that supplied an anchor gets it registered even
                # when the name index answered first, so a later fact from
                # the same source row resolves through the anchor too.
                if identity_anchor:
                    self._identity_anchor_index[identity_anchor] = person.id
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
            canonical_suffix = index_key[2]
            if (
                canonical_suffix is not None
                and canonical_suffix.startswith(_COMPOSITE_SUFFIX_PREFIX)
            ):
                siblings = self._composite_suffixes.setdefault(
                    (key.given, key.surname), [],
                )
                if canonical_suffix not in siblings:
                    siblings.append(canonical_suffix)
        if identity_anchor:
            self._identity_anchor_index[identity_anchor] = person.id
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

    def _register_variant_key(
        self,
        given: str,
        surname: str,
        variant_table: VariantTable,
        birth_date: str | None,
        birth_place: str | None,
        parent_pair: Iterable[tuple[str, str]],
    ) -> "person_identity.RegisterVariantIdentityKey | None":
        """The M097/S04 (R191) parent-pair+birth key for one child mention.

        ``None`` when the field rollback (``register_variant_dedup``) is off,
        and ``None`` whenever the mention does not state every part the key
        needs (a matchable name, a FULL birth date, a birth place, exactly
        two distinct matchable parent names) -- in both cases the caller
        keeps the historic minting exactly."""
        if not self.register_variant_dedup:
            return None
        return person_identity.register_variant_identity_key(
            given,
            surname,
            birth_date=birth_date,
            birth_place=birth_place,
            parent_pair=parent_pair,
            variant_table=variant_table,
        )

    def get_or_create_register_child(
        self,
        given: str,
        surname: str,
        variant_table: VariantTable,
        depth: int,
        identity_suffix: str | None = None,
        *,
        birth_date: str | None = None,
        birth_place: str | None = None,
        parent_pair: Iterable[tuple[str, str]] = (),
        identity_anchor: str | None = None,
    ) -> Person:
        """Get-or-create one register row's child, keyed on its own content
        (M097/S04, R191).

        The defect this closes is a cross-DOCUMENT one: two register volumes
        transcribe the same child, and the identity suffix each volume mints
        is document-local (one volume keys the child on its parent pair, the
        other on a birth-year collision suffix, or on nothing), so the same
        child becomes two identities. When one row's parent edge is then
        refused by an ordinary gate, the second identity keeps only the other
        parent and exports as a half family beside the child's real family.
        The existing post-crawl merges cannot repair it either: they require
        the two identities' recorded parent SETS to agree, and one of them
        records a single parent.

        So the rejoin happens here, at mint time, on the record's own stated
        content: a mention stating the same name key, the same FULL birth
        date, the same birth place and the same two parent names as an
        identity already minted in this run joins that identity instead of
        minting a second one. The join is routed through
        :meth:`get_or_create_person` with the bound identity's own index
        suffix, so the ordinary bookkeeping (widen the name sets, lower
        ``depth_discovered``, register a source anchor) happens exactly as it
        does for any repeat mention.

        Additive by construction, and that is the INV-02 argument: the key is
        only ever CONSULTED, never used to mint. A mention with no key, no
        binding or a stale binding takes the historic path unchanged, so
        nothing that merges today can split. A differing day, a differing
        place, a year-only date, a missing place or a different parent pair
        all derive a different key (or none), so conflicting birth data and
        distinct parent pairs never merge -- exact canonical equality only,
        never similarity and never a tolerance.

        A binding is validated at read time against ``_people`` and the
        identity index; a binding whose person was merged away (or is no
        longer indexed) is dropped rather than served. Idempotent: a second
        mention of the same row finds the binding and joins the same person.

        One INFO ledger line records the rejoin, name-free (person id plus a
        truncated opaque digest), so the decision is reviewable in the run log
        without putting a name or a date in it (INV-05)."""
        key = self._register_variant_key(
            given, surname, variant_table, birth_date, birth_place, parent_pair,
        )
        if key is not None:
            bound_id = self._register_variant_index.get(key.stable_id)
            if bound_id is not None:
                bound_key = (
                    self.identity_index_key_for_person(bound_id)
                    if bound_id in self._people
                    else None
                )
                if bound_key is not None:
                    logger.info(
                        "[register-variant] action=rejoin "
                        "reason=same-name-birth-date-place-parent-pair "
                        "person=%s key=%s",
                        bound_id,
                        key.stable_id[:12],
                    )
                    return self.get_or_create_person(
                        given, surname, variant_table, depth,
                        identity_suffix=bound_key[2],
                        identity_anchor=identity_anchor,
                    )
                self._register_variant_index.pop(key.stable_id, None)
        person = self.get_or_create_person(
            given, surname, variant_table, depth,
            identity_suffix=identity_suffix,
            identity_anchor=identity_anchor,
        )
        if key is not None:
            self._register_variant_index[key.stable_id] = person.id
        return person

    def identity_index_snapshot(
        self,
    ) -> dict[tuple[str, str, str | None], str]:
        """A read-only copy of the canonical identity index.

        The index is the one ``get_or_create_person`` writes and reads:
        ``(canonical given, canonical surname, canonical identity suffix)
        -> person id`` (M070/S01). The review replay mirrors it so a
        split/rejoin question can be answered against exactly the
        population the live crawl built -- never a replay-side
        reconstruction of the same rule.

        A copy is returned on purpose: callers may read and compare it but
        cannot mutate the graph's identity routing. Non-matchable names
        (D-08) are absent because ``get_or_create_person`` never indexes
        them."""
        return dict(self._identity_index)

    def identity_index_key_for_person(
        self, person_id: str,
    ) -> tuple[str, str, str | None] | None:
        """The canonical identity-index key a person is registered under.

        The inverse of ``identity_index_snapshot`` for one person id, used
        by the crawl's same-content spouse reconciliation (M070/S04): when
        a mention names an already-recorded spouse, passing that spouse's
        own index suffix to ``get_or_create_person`` returns the SAME node
        instead of minting a second one under a freshly resolved suffix.
        ``None`` when the person has no matchable index key (a D-08 partial
        name, or a node minted outside the index)."""
        for index_key, indexed_id in self._identity_index.items():
            if indexed_id == person_id:
                return index_key
        return None

    def resolve_extraction_suffix(
        self, given: str, surname: str, variant_table: VariantTable,
        birth_year: str | None, birth_place: str | None,
        identity_suffix: str | None,
    ) -> str | None:
        """Drop a document-derived identity suffix when the unsuffixed
        DEFAULT identity already is this person (M069/S01).

        Extraction's within-document same-name split is graph-free: it
        suffixes one same-named row of a document from that row's own birth
        data so two same-named rows of one document cannot merge. The suffix
        is a *document-local* disambiguator, not a claim that an identity
        already recorded from another subject's pass is a different person.
        When a document is re-parsed under a second subject (subject
        matching is name-only across the whole document), the first-listed
        same-named row wins the unsuffixed slot and a later row -- possibly
        the one the graph already holds as its default -- receives a
        birth-data suffix, minting a duplicate node for one real person (the
        measured Alide shape: 4 exported records for 3 people).

        The guard is positive evidence only, using the machinery's own
        comparison (INV-02, no heuristic): if the default identity under
        (given, surname) exists and ``_fact_positively_agrees_with_variant``
        holds against the fact's OWN stated birth data, the suffix is
        dropped and the caller routes to the default. A differing year, a
        differing place, no stated data on either side, or no default
        identity keeps the suffix exactly as before. ``agreeing_suffix_rejoin``
        False restores the pre-M069 pass-through.

        The fact's record-context (D074) birth data is deliberately NOT
        consulted: context is identity-routing metadata, not what the row
        states, and this guard is a same-person decision. Parent-pair
        suffixes (register identities keyed on the parent couple) are not
        birth-data disambiguators and callers must not pass them here."""
        if not identity_suffix or not self.agreeing_suffix_rejoin:
            return identity_suffix
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            return identity_suffix
        default_id = self._identity_index.get((key.given, key.surname, None))
        if default_id is None:
            return identity_suffix
        default = self._people[default_id]
        if not _fact_states_the_same_vitals(default, birth_year, birth_place):
            return identity_suffix
        logger.debug(
            "[agreeing-suffix] action=drop-suffix reason=default-agrees "
            "person=%s",
            default_id,
        )
        return None

    def resolve_identity_suffix(
        self, given: str, surname: str, variant_table: VariantTable,
        birth_year: str | None, birth_place: str | None,
        death_year: str | None = None, death_place: str | None = None,
        death_context: DeathContext | None = None,
        fact_parent_names: tuple[tuple[str, str], ...] | None = None,
        fact_is_parent: bool = False,
        *, source_less: bool = False,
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
        are one split identity, not one node per stated shape. A fact
        stating at least two vital datums instead receives the composite
        digest (_composite_identity_suffix) built from every datum it
        states -- birth year + birth place + death year + death place --
        which is canonical by construction (digit-free, so
        _canonical_identity_suffix leaves it unchanged). That is the E5
        seam's key: two same-named same-year people from different
        villages no longer collide on the single year suffix.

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
        it, the fact routes to the default identity, with one exception
        (M060/S03): an EXACT-suffix rejoin. If the fact states its own
        birth data (birth_year and/or birth_place, never record-context
        data) and an already-split-off identity is indexed under exactly
        the canonical form of that stated data, the fact rejoins it --
        that index key is positive, exact evidence, the same data that
        split the person off in the first place, not the within-threshold
        tolerance (which alone never routes anything). The lookup is one
        identity-index dict get, never a variant scan; a stated year that
        merely falls inside the tolerance without naming an existing key
        keeps the historic default routing. Zero exact matches (the
        normal case) keeps the current behaviour; the index key is unique
        by construction, so there is no "multiple exact matches" case to
        resolve. Without such an exact key there is still no signal that
        a non-conflicting fact belongs to anyone else, and that residual
        stays conservative, deliberately recorded as open work in
        docs/open_tasks.md. ``exact_suffix_identity_route=False`` on the
        graph restores the pre-M060 default routing exactly (the rollback
        switch, plumbed from ``CrawlConfig`` by ``crawl.run_crawl``).

        Death data splits on three signals. Death-before-birth is
        physically impossible for one person (M032). Two distinct dated
        death events -- different years, when neither identity states a
        birth year -- are two people, the P240/P249 shape (R099,
        M050/S03): a death register is the identity's only dated anchor,
        so a second death record for the same name at a different year
        cannot be the same person with a source error. A date-less
        "died" context on one side against a dated death on the other
        (M091) is the third: the two records are DISJOINT (the child
        states a birth, the adult states a dated death), so no field-level
        conflict can see them -- gated on no positive birth agreement, so
        a shared birth datum still reads the pair as one person (the
        M047/S03 shape). A same-year
        day/month difference is one event reported twice and stays a
        note-level disagreement. When either identity is birth-anchored
        the M047/S03 policy still applies: name + birth data already
        agree, so a death datapoint disagreement is a reviewable note,
        never a split.

        M070/S02 narrows that birth-anchored policy at one boundary:
        death-before-birth OVERRIDES a birth-PLACE-only agreement when
        both sides state a birth year and those years differ. The shared
        village no longer suppresses a physical impossibility for two
        provably distinct people (the extraction same-sheet merge already
        splits on it without a place guard). Equal stated years, or a
        missing year on either side, keep the M047/S03 data-error reading
        exactly -- the override is not a general death conflict.

        ``source_less`` (M064/S03) marks a fact that carries NO source
        document of its own for the vital data it states -- the caller's
        ``FactSource``/``document_url`` is absent, so the datapoint is a
        claim nothing in the record evidences. With the graph's
        ``source_less_mint_guard`` on (the default) such a fact may not
        mint a competing identity: on the conflict path it stays on the
        existing default identity, that identity receives an INV-03 note
        explaining the withheld split, and one name-free DEBUG ledger line
        records the two ids. ``source_less_mint_guard=False`` restores the
        pre-M064 minting exactly (the fact splits off its own node). A
        sourced fact (``source_less=False``, every existing caller) is
        untouched. The D074 record-context data is deliberately NOT
        source-less: the record does state it, in another block, and its
        routing/minting behaviour is the reviewed M010 contract.

        The same guard covers the AGREEING fact (M064/S03 T02), keyed on
        data rather than provenance: when the fact's stated birth data
        positively agrees with the default identity
        (``_fact_positively_agrees_with_variant`` -- every stated pair
        conflict-free, at least one equal) that agreement is evidence of
        the same person, so no competing identity is minted. The one
        reachable shape is a name with no birth year on either side and a
        shared birth place whose dated death events differ (the R099
        shape): birth agreement and the death event disagree, so the
        agreement is ambiguous, the split is withheld with an INV-03 note
        and the disagreement lands as the ordinary M047/S03 reviewable
        note. R099's death-register reach (no birth data stated on either
        side, nothing to agree on) is untouched. This mirrors M032's
        precedent, where a positively agreeing birth datum already gates
        the death-before-birth split off. A fact whose birth data merely
        agrees in the no-conflict sense keeps its historic routing (the
        default identity, silently -- the guard has nothing to withhold).
        ``source_less_mint_guard=False`` restores the pre-M064 split for
        this half as well."""
        if not birth_year and not birth_place and not death_year and not death_place:
            return None
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            # D-08: a key missing either name part is never indexed (see
            # ``get_or_create_person``), so there is no default or variant
            # this fact could conflict with. A partially-named identity is
            # identified by its source anchor instead, never by a
            # birth-data suffix; return before any variant scan.
            return None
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
                if _fact_positively_agrees_with_variant(
                    person, birth_year, birth_place, death_year, death_place,
                )
            ]
            if len(agreeing) == 1:
                self._log_composite_rejoin(
                    agreeing[0],
                    len(_stated_identity_datums(
                        birth_year, birth_place, death_year, death_place,
                    )),
                )
                return self._log_identity_rejoined(agreeing[0])
            # the tolerance beside an equal place agrees with both, which is
            # the measured split-identity shape (a register-parent-pair
            # variant and a stated-year variant of the same name). Among
            # variants that already agree, prefer the one whose recorded
            # birth year is EXACTLY the fact's own -- the same positive,
            # exact evidence class as the exact-suffix rejoin below, and the
            # only thing that keeps a repeat mention of the split person from
            # minting a fresh competing default node. Still no preference when
            # zero or two-plus variants state that year: an ambiguous year is
            # not a routing signal (INV-02).
            stated_year = _extract_year(birth_year)
            if stated_year is not None:
                exact = [
                    agreed for agreed in agreeing
                    if _extract_year(agreed[1].birth_year) == stated_year
                ]
                if len(exact) == 1:
                    self._log_composite_rejoin(
                        exact[0],
                        len(_stated_identity_datums(
                            birth_year, birth_place, death_year, death_place,
                        )),
                    )
                    return self._log_identity_rejoined(exact[0])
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
        #
        # M064/S03 T02: the split fires as this signal says, but the mint guard
        # down the conflict path may withhold it when the fact's birth data
        # positively agrees with the default (a shared birth place, no birth
        # year on either side) -- see _withhold_agreeing_mint. A death-register
        # fact stating no birth data at all has nothing to agree on, so R099's
        # own reach is untouched.
        birth_agrees_with_default = _fact_positively_agrees_with_variant(
            existing, birth_year, birth_place,
        )
        death_before_birth = (
            _death_precedes_birth(death_year, existing.birth_year)
            or _death_precedes_birth(existing.death_year, birth_year)
        )
        # M070/S02: death-before-birth overrides a PLACE-ONLY agreement.
        # Two same-named people from one village (equal birth place) whose
        # birth years differ and whose death precedes the other's birth are
        # provably distinct -- the extraction same-sheet merge already
        # splits on that impossibility without a place guard. The override
        # is deliberately narrow: BOTH sides must state a birth year and
        # the years must differ. When the years are equal (or either side
        # states none) a death before birth is a lifespan data error on one
        # person, and the M047/S03 note-only policy stays exactly as it was
        # (tests/test_identity_death_only_split.py pins that half).
        stated_birth_year = _extract_year(birth_year)
        existing_birth_year = _extract_year(existing.birth_year)
        distinct_stated_birth_years = (
            stated_birth_year is not None
            and existing_birth_year is not None
            and stated_birth_year != existing_birth_year
        )
        death_before_birth_overrides_agreement = (
            birth_agrees_with_default
            and death_before_birth
            and distinct_stated_birth_years
        )
        death_event_split = (
            birth_year is None
            and existing.birth_year is None
            and _distinct_dated_death_events(death_year, existing.death_year)
        )
        died_vs_dated_death_split = (
            not birth_agrees_with_default
            and not _fact_parents_agree_with_existing(
                self, existing_id, fact_parent_names, variant_table,
            )
            and _date_less_died_vs_dated_death(
                death_context, death_year, existing.death_context, existing.death_year,
            )
        )
        # M091: a birth-stating PARENT (grandparent/mother) against a
        # dated-death default that died within a child lifespan of that birth
        # cannot be one person -- the parent is an adult, the default died
        # young. This is the order-independence half: the grandparent sheet
        # may arrive before the children sheet that mints the b.1885 identity.
        parent_birth_vs_dated_death_split = (
            not birth_agrees_with_default
            and fact_is_parent
            and not _fact_parents_agree_with_existing(
                self, existing_id, fact_parent_names, variant_table,
            )
            and _birth_within_child_lifespan_of_death(birth_year, existing.death_year)
        )
        conflicts_with_default = (
            (
                death_before_birth
                and (
                    not birth_agrees_with_default
                    or death_before_birth_overrides_agreement
                )
            )
            or death_event_split
            or died_vs_dated_death_split
            or parent_birth_vs_dated_death_split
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
            # Exact-suffix rejoin (M060/S03). The fact's OWN stated data can
            # itself be the disambiguator an already-split-off identity is
            # indexed under: when that exact index key exists and names a
            # different person, this fact is a repeat mention of that
            # person, and returning the suffix rejoins it. This is positive,
            # EXACT evidence -- one identity is indexed under exactly the
            # canonical form of the data this fact states -- not a relaxation
            # of the within-threshold tolerance, which still never routes
            # anything on its own (a near-miss year like 1883 against an 1888
            # identity stays on the default; see
            # tests/test_identity_exact_suffix.py).
            #
            # M080/S01 T02: the split key can now be the composite form
            # (_composite_identity_suffix), so the lookup tries the composite
            # key first and the historic single-datum canonical key second,
            # keeping the pre-M080 form working byte-identically. Either way
            # it is a bounded number of dict gets on the identity index: no
            # variant scan, no new identity minted, and a missing key keeps
            # the historic default routing. A data-less mention states no
            # suffix at all and is untouched. The keys are canonical
            # (_canonical_identity_suffix leaves the digit-free composite
            # token unchanged), the same form get_or_create_person indexed,
            # so this compares the machinery's own vocabulary and never an
            # edit distance (INV-02). ``exact_suffix_identity_route=False``
            # skips the lookup entirely, restoring the pre-M060 default path
            # exactly (the field rollback switch; see config.CrawlConfig).
            if self.exact_suffix_identity_route and (birth_year or birth_place):
                exact_suffixes: list[str] = []
                composite_suffix = _composite_identity_suffix(
                    birth_year, birth_place, death_year, death_place,
                )
                if composite_suffix:
                    exact_suffixes.append(composite_suffix)
                single_suffix = _canonical_identity_suffix(
                    birth_year or birth_place,
                )
                if single_suffix and single_suffix not in exact_suffixes:
                    exact_suffixes.append(single_suffix)
                for exact_suffix in exact_suffixes:
                    exact_id = self._identity_index.get(
                        (key.given, key.surname, exact_suffix),
                    )
                    if exact_id is None or exact_id == existing_id:
                        continue
                    if self._prefer_default_over_exact_suffix(
                        existing, exact_id, birth_year, birth_place,
                        death_year, death_place,
                    ):
                        return None
                    self._log_composite_rejoin(
                        (exact_suffix, self._people[exact_id]),
                        len(_stated_identity_datums(
                            birth_year, birth_place, death_year, death_place,
                        )),
                    )
                    return self._log_identity_rejoined(
                        (exact_suffix, self._people[exact_id]),
                    )
                # A partial repeat mention of a composite split identity
                # states only a subset of the datums the digest encodes, so
                # it cannot recompute the key. If exactly one composite
                # identity exists for this name, and its recorded data is
                # EXACTLY what the fact states for every pair both sides
                # state (_fact_states_the_same_vitals, never the tolerance),
                # that is the same exact-evidence class as the key hit and
                # the fact rejoins it. Two or more composite identities are
                # ambiguous and route nowhere (INV-02's conservative side).
                composite_variants = self._composite_variants(
                    key.given, key.surname,
                )
                if len(composite_variants) == 1:
                    variant_suffix, variant_id = composite_variants[0]
                    if variant_id != existing_id and (
                        not self._prefer_default_over_exact_suffix(
                            existing, variant_id, birth_year, birth_place,
                            death_year, death_place,
                        )
                        and _fact_states_the_same_vitals(
                            self._people[variant_id], birth_year, birth_place,
                            death_year, death_place,
                        )
                    ):
                        logger.debug(
                            "[identity-composite] action=rejoin "
                            "reason=exact-partial person=%s",
                            variant_id,
                        )
                        return self._log_identity_rejoined(
                            (variant_suffix, self._people[variant_id]),
                        )
            # Otherwise the fact belongs to the default identity exactly as
            # before. Still no variant PREFERENCE here: a stated year that
            # merely falls inside the tolerance is not a signal this fact is
            # anyone but the default person (see
            # tests/test_identity_split_rejoin.py's guards). This is the hot
            # path (an ordinary repeat mention), so it must not pay for the
            # variant scan below.
            return None
        # Split-off variants under this name. Scanning the identity index
        # is acceptable here: this only runs once a conflict against the
        # default made a split decision necessary -- the ordinary dedup
        # path never reaches it.
        agreeing = [
            (suffix, person)
            for suffix, person in self._split_off_variants(key.given, key.surname)
            if _fact_positively_agrees_with_variant(
                person, birth_year, birth_place, death_year, death_place,
            )
        ]
        if len(agreeing) == 1:
            self._log_composite_rejoin(
                agreeing[0],
                len(_stated_identity_datums(
                    birth_year, birth_place, death_year, death_place,
                )),
            )
            return self._log_identity_rejoined(agreeing[0])
        # M080/S01 (E5 seam 1): a fact stating at least two vital datums
        # splits on the composite of ALL of them (birth year + birth place +
        # death year + death place), not on the first one available. Two
        # same-named same-year people from different villages used to share
        # the year suffix and fuse; the composite key separates them on the
        # place and the death data while staying year-free (a digit-free
        # digest, so it can never be read back as a birth year). A
        # single-datum fact (or a fact whose only parseable datum is one
        # value) keeps the historic canonical suffix exactly -- there is
        # nothing extra to hash.
        composite_suffix = _composite_identity_suffix(
            birth_year, birth_place, death_year, death_place,
        )
        minted_suffix = composite_suffix or _canonical_identity_suffix(
            birth_year or birth_place or death_year or death_place
        )
        # The agreeing-fact half (M064/S03 T02). ``birth_agrees_with_default``
        # is exactly ``_fact_positively_agrees_with_variant`` against the
        # default identity -- the M032 precedent's own predicate. It is the
        # primary decision: a fact whose stated birth data positively agrees
        # with the default identity is not evidence of a second person, so it
        # may not mint a competing identity even when some other stated datum
        # pulls the other way. Checked before the provenance signal because
        # the data agreement would withhold the split for a sourced fact too;
        # the source-less case only ever adds provenance to the same refusal.
        if (
            self.source_less_mint_guard
            and birth_agrees_with_default
            and not death_before_birth_overrides_agreement
        ):
            return self._withhold_agreeing_mint(
                key, existing, minted_suffix, birth_year, death_year,
            )
        if self.source_less_mint_guard and source_less:
            return self._withhold_source_less_mint(
                key, existing, minted_suffix, birth_year, death_year,
            )
        if composite_suffix is not None:
            # One name-free ledger line per composite mint (INV-05): the
            # datum COUNT and the conflicting default identity's id only --
            # never a name, a place value or any document text. The split
            # person does not exist yet, so there is no created id to name
            # either. Countable from the log without trusting a name.
            logger.debug(
                "[identity-composite] action=mint datums=%d person=%s",
                len(_stated_identity_datums(
                    birth_year, birth_place, death_year, death_place,
                )),
                existing.id,
            )
        return minted_suffix

    def _prefer_default_over_exact_suffix(
        self,
        default: Person,
        exact_id: str,
        birth_year: str | None,
        birth_place: str | None,
        death_year: str | None = None,
        death_place: str | None = None,
    ) -> bool:
        """Should an exact-suffix hit yield to the unsuffixed default?

        The M069/S01 guard, extracted so the single-datum key hit and the
        composite-form hit share one rule (M080/S01 T02): a split variant
        indexed under exactly this data must not shadow a DEFAULT identity
        that states the same data. If the default states the fact's vitals
        exactly (``_fact_states_the_same_vitals``, all four datums now that
        the composite key encodes death data), the suffix is not
        disambiguating vitals at all -- it is the residue of a
        within-document split that already duplicated this person -- so the
        fact belongs to the default. Without agreement the historic rejoin
        is unchanged (the variant states data the default does not).

        ``agreeing_suffix_rejoin=False`` restores the pre-M069 behaviour (no
        default preference), exactly as before."""
        if not self.agreeing_suffix_rejoin:
            return False
        if not _fact_states_the_same_vitals(
            default, birth_year, birth_place, death_year, death_place,
        ):
            return False
        logger.debug(
            "[agreeing-suffix] action=prefer-default reason=default-agrees "
            "variant=%s person=%s",
            exact_id,
            default.id,
        )
        return True

    def _withhold_agreeing_mint(
        self,
        key: PersonKey,
        existing: Person,
        minted_suffix: str | None,
        birth_year: str | None,
        death_year: str | None = None,
    ) -> str | None:
        """The M064/S03 agreeing-fact mint guard's decision, in one place.

        The fact's stated birth data positively agrees with the default
        identity -- every pair both sides state is conflict-free under
        ``_describe_conflict`` and at least one stated pair is EQUAL under the
        machinery's own comparison (the same extracted year, or
        ``normalize_place``-equal place). That agreement is evidence of the
        SAME person, so the competing identity the conflict would have minted
        is withheld and the fact stays on the default.

        The one reachable shape is the R099 death-event disagreement: a name
        that states no birth year on either side and the same birth place, but
        two differently dated death events. Two signals point opposite ways --
        the birth datum agrees, the dated death event does not -- so the
        agreement is AMBIGUOUS, and this method withholds the split with an
        INV-03 note rather than guessing either way (M032's precedent: a
        positively agreeing birth datum already gates the death-before-birth
        split off the same way). The death disagreement then lands as the
        ordinary M047/S03 reviewable note through ``merge_person_attrs``.
        R099's own reach is untouched where the two identities state no
        positively agreeing birth datum at all (the death-register shape: no
        birth data on either side): there is nothing to agree on, so the
        death event stays the only anchor and the split stands.

        The note names the withheld split only (stated years never appear in
        it), and one DEBUG ledger line reports the reason and the two ids --
        ``person`` is the identity that keeps the fact, ``related`` the
        already-existing identity (if any) the mint would have landed on.
        The note is appended once (a repeat mention leaves it single) while
        the ledger line is emitted once per suppressed mint.

        Returns ``None`` -- the routing decision, not a suffix: the caller
        lands on the default identity. INV-03's shape (the rejected split,
        never the person) and INV-02's: no name comparison and no similarity
        measure is involved, only the machinery's own data comparisons."""
        related_id = (
            self._identity_index.get((key.given, key.surname, minted_suffix))
            if minted_suffix
            else None
        )
        related_id = related_id if related_id != existing.id else None
        note = (
            "A birth datapoint positively agrees with this identity while "
            "another stated datum disagrees; the competing same-name split it "
            "would have minted was withheld and the fact kept here -- verify "
            "against the source documents."
        )
        if note not in existing.notes:
            existing.notes.append(note)
        logger.debug(
            "[identity-mint-guard] action=route reason=ambiguous-birth-agreement "
            "person=%s related=%s birth=%s death=%s",
            existing.id,
            related_id or "-",
            _extract_year(birth_year) or "-",
            _extract_year(death_year) or "-",
        )
        return None

    def _withhold_source_less_mint(
        self,
        key: PersonKey,
        existing: Person,
        minted_suffix: str | None,
        birth_year: str | None,
        death_year: str | None = None,
    ) -> str | None:
        """The M064/S03 source-less mint guard's decision, in one place.

        A conflict against the default identity would split the fact off
        onto a fresh canonical suffix. When that fact carries no source
        document, the split is withheld: the fact routes to the default
        identity exactly as it would without the conflict, the default gets
        an INV-03 note naming the withheld split (ids and stated years
        only, never a name, a place value or source text), and one DEBUG
        ledger line reports the reason and the two ids -- ``person`` is the
        identity that keeps the fact, ``related`` the already-existing
        identity (if any) the mint would have landed on. The note is appended
        once (a repeat mention leaves it single) while the ledger line is
        emitted once per suppressed mint, so the number of withheld splits
        stays directly countable from the log.

        Returns ``None`` -- the routing decision, not a suffix: the caller
        lands on the default identity. This is INV-03's shape (the rejected
        split, never the person) and INV-02's: no name comparison and no
        similarity measure is involved, only the fact's missing source."""
        related_id = (
            self._identity_index.get((key.given, key.surname, minted_suffix))
            if minted_suffix
            else None
        )
        related_id = related_id if related_id != existing.id else None
        note = (
            "A source-less birth datapoint (no citing document) conflicted with "
            "this identity; the competing same-name split it would have minted "
            "was withheld and the fact kept here -- verify against the source "
            "documents."
        )
        if note not in existing.notes:
            existing.notes.append(note)
        logger.debug(
            "[identity-mint-guard] action=route reason=source-less-mint "
            "person=%s related=%s birth=%s death=%s",
            existing.id,
            related_id or "-",
            _extract_year(birth_year) or "-",
            _extract_year(death_year) or "-",
        )
        return None

    def _rebuild_composite_suffix_index(self) -> None:
        """Recompute ``_composite_suffixes`` from ``_identity_index``
        (M080/S01 T02).

        Only the post-crawl identity merge rewrites the name index in bulk
        (it may drop one of two composite keys), so this O(index) rebuild
        runs once per merge, never on the ordinary resolution path."""
        self._composite_suffixes = {}
        for (given_key, surname_key, suffix), _person_id in self._identity_index.items():
            if suffix is None or not suffix.startswith(_COMPOSITE_SUFFIX_PREFIX):
                continue
            siblings = self._composite_suffixes.setdefault(
                (given_key, surname_key), [],
            )
            if suffix not in siblings:
                siblings.append(suffix)

    def _composite_variants(
        self, given_key: str, surname_key: str,
    ) -> list[tuple[str, str]]:
        """The (composite suffix, person id) pairs already split off under
        this canonical (given, surname), one dict get (M080/S01 T02).

        A partial repeat mention of a composite split identity states only
        some of the datums the composite digest encodes, so it cannot
        recompute the key. The per-name list lets the exact-suffix route ask
        whether exactly ONE composite identity exists for the name and, if
        so, whether its recorded data exactly agrees with the fact's (the
        caller's ``_fact_states_the_same_vitals`` -- exact equality, never the
        within-threshold tolerance). Two or more composite identities are
        ambiguous and route nowhere, exactly the conservative shape the
        conflict-path variant scan uses."""
        return [
            (suffix, self._identity_index[(given_key, surname_key, suffix)])
            for suffix in self._composite_suffixes.get((given_key, surname_key), ())
            if (given_key, surname_key, suffix) in self._identity_index
        ]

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

    def _recorded_parent_statements(
        self, person_id: str,
    ) -> frozenset[ParentStatement] | None:
        """The row-statements persisted on one child's parent edges, or
        None when the statement side is not complete (M068/S02).

        The comparison the identity guard needs is statement-vs-statement,
        so the recorded side must be the statement captured at record time
        -- never re-derived from the parent nodes, which is exactly what
        drifted in the Alide failure (three re-reads resolved one row's
        parent names to three different node sets).

        None means "unknown/incomplete", never "no parents":

        - the person is not a node of the parent-child graph at all (the
          same absent-node reading ``_recorded_parents`` documents: a
          split-off identity exists in ``_people`` before its first
          parent-child edge does), or
        - any recorded parent edge lacks a statement (an edge recorded
          before statements were persisted, or one whose row's parent name
          was not matchable -- D-08).

        In both cases the caller keeps the pre-M068 id-based comparison
        exactly.  An empty parents set is the caller's own concern, not
        this method's."""
        if not self._parent_child_graph.has_node(person_id):
            return None
        statements: set[ParentStatement] = set()
        for parent_id in self._parent_child_graph.predecessors(person_id):
            statement = self._parent_child_graph.edges[
                parent_id, person_id
            ].get("parent_statement")
            if statement is None:
                return None
            statements.add(statement)
        return frozenset(statements)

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

    def _log_composite_rejoin(
        self, agreed: tuple[str, Person], datums: int,
    ) -> None:
        """One name-free DEBUG ledger line when a COMPOSITE-suffix rejoin
        routes (M080/S01 T02), mirroring the mint-side ledger line.

        ``datums`` is the number of vital datums the fact states -- a count,
        never a value -- and the line carries only the person id. Safe to
        paste into a bug report verbatim (INV-05), and countable without
        trusting a display name. Non-composite (single-datum) rejoins keep
        their historic [identity-rejoined] line only."""
        suffix, person = agreed
        if suffix is None or not suffix.startswith(_COMPOSITE_SUFFIX_PREFIX):
            return
        logger.debug(
            "[identity-composite] action=rejoin datums=%d person=%s",
            datums,
            person.id,
        )

    def resolve_exact_birth_year_variant(
        self,
        given: str,
        surname: str,
        variant_table: VariantTable,
        birth_year: str | None,
    ) -> str | None:
        """The identity suffix of the split-off same-name identity that states
        EXACTLY this birth year (M060/S05).

        ``resolve_identity_suffix`` keeps its no-conflict path scan-free: a
        row whose stated year sits inside ``CONFLICTING_YEAR_GAP_THRESHOLD``
        of the default is treated as the default person, because a stated
        year difference alone is ordinary calendar/typo drift. That is right
        for a repeat mention and wrong for a row that STATES the year of a
        person the crawl has already split off: the 1888 groom row whose
        1882-looking default is really his same-named relative.

        This is the caller-selectable companion for those rows. It is
        deliberately NOT part of ``resolve_identity_suffix``: it scans the
        split-off variants, so only the low-volume callers (a document's
        marriages and parent-child pairs, which are a handful per document)
        may use it, never the per-mention hot path.

        The evidence is exact and positive: the row's own stated year must
        equal the variant's recorded birth year, compared through the
        machinery's own ``_extract_year`` (no tolerance, no edit distance,
        INV-02). Zero matches (the normal case) and two-plus matches both
        return ``None`` -- an ambiguous year is not a routing signal, and the
        historic default routing stands. ``exact_suffix_identity_route=False``
        disables it with the rest of the M060/S03 route (the field rollback).
        """
        if not self.exact_suffix_identity_route:
            return None
        stated_year = _extract_year(birth_year)
        if stated_year is None:
            return None
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            return None
        matches = [
            (suffix, person)
            for suffix, person in self._split_off_variants(key.given, key.surname)
            if _extract_year(person.birth_year) == stated_year
        ]
        if len(matches) != 1:
            return None
        suffix, person = matches[0]
        logger.info(
            "[identity-exact-year] %s states birth year %s, the recorded year of the "
            "split-off identity %r; routing this row there instead of the default",
            person.display_name(), stated_year, suffix,
        )
        return suffix

    def identity_year_differs(
        self,
        given: str,
        surname: str,
        variant_table: VariantTable,
        birth_year: str | None,
        *,
        identity_suffix: str | None = None,
    ) -> bool:
        """Does the identity this row would otherwise join state a
        DIFFERENT birth year from the row's own? (M060/S05)

        The cheap, one-dict-get precheck for
        ``resolve_stated_family_identity_suffix``: only a row whose stated
        year DISAGREES with the identity it is being routed onto can be
        evidence of a second same-named person, so the caller derives the
        row's stated family -- the expensive half, which walks the document's
        own parent-child facts -- only for those rows. A missing year on
        either side, an unstated target, and an equal year all answer False;
        the per-mention hot path never reaches this method.

        ``identity_suffix`` names the identity the row would otherwise join:
        ``None`` (the default) for the ordinary case, or the suffix
        ``resolve_identity_suffix`` just returned. The real corpus's measured
        shape has no unsuffixed default at all -- every same-named row rejoins
        a register-parent-pair variant -- so a precheck that only read the
        default key could never fire there.
        """
        stated_year = _extract_year(birth_year)
        if stated_year is None:
            return False
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            return False
        existing_id = self._identity_index.get(
            (key.given, key.surname, _canonical_identity_suffix(identity_suffix)),
        )
        if existing_id is None:
            return False
        target_year = _extract_year(self._people[existing_id].birth_year)
        return target_year is not None and target_year != stated_year

    def resolve_stated_family_identity_suffix(
        self,
        given: str,
        surname: str,
        variant_table: VariantTable,
        birth_year: str | None,
        *,
        couple_members: Iterable[tuple[str, str]] = (),
        identity_suffix: str | None = None,
    ) -> str | None:
        """The identity suffix a row mints for itself when the record states
        a family for its own birth year that the identity it would otherwise
        join does not have (M060/S05).

        The measured defect: two same-named people state 1882 and 1888 (six
        years apart, inside ``CONFLICTING_YEAR_GAP_THRESHOLD``) and the same
        birth place. ``resolve_identity_suffix`` sees no conflict, so the
        1888 row's fact -- and the family the same record states for it --
        merges onto the 1882 default: the wrong wife, the wrong children, and
        a borrowed 1913 union. Stopping the loss after the fact (the merge
        guard and the exact-year reroute) is not enough; the split identity
        has to be MINTED from the row that states the other year.

        The evidence is the record's own family, row-scoped: the caller
        passes only the members the SAME record states for this row
        (``crawl`` derives them from the parent-child facts sharing the
        row's evidence snippet), never a name+year sweep across the whole
        document -- a compilation document repeats a name in many unrelated
        sheets, and sweeping it is how one row collects thirteen spouses.

        ``couple_members`` are the co-parent and the children the record
        places under the row's own pair -- the family the row FORMS. That is
        the row's own stated parent pair (the row plus its co-parent) plus the
        children the same record places under exactly that pair.
        ``crawl`` derives them pair-scoped, never block- or document-wide, and
        a row stated with more than one co-parent contributes nothing.

        Deliberately NOT included: the pair the row was BORN into (a child
        row's father/mother cells). That pair is already the evidence of the
        existing parent-pair split (``resolve_child_identity_suffix_for_parent_conflict``,
        which acts on a full stated pair against recorded parents), and
        re-deciding it here minted identities on every register row whose
        parent cells merely spelled a recorded parent differently -- measured
        on the warm cache. One signal, one home.

        ``identity_suffix`` names the identity the row would otherwise join
        -- ``None`` for the default, or the suffix ``resolve_identity_suffix``
        returned for this row. The measured corpus has both shapes: a row that
        lands on the unsuffixed default, and (far more often) a row that
        rejoins a register-parent-pair variant because that variant is the
        only identity the name has. Both must be able to mint, otherwise the
        row's own stated year never becomes evidence at all.

        A suffix is minted only when ALL of these hold:

        - the row states its own birth year, the join target exists and
          states a DIFFERENT birth year (an equal year is not two people; a
          missing year on either side is no evidence);
        - the record states a family for the row (a non-empty
          ``couple_members``); and
        - the join target positively HAS a recorded family to be different
          from (parents, spouses or children), and it shares no member with
          the stated family.

        Sharing a member, an empty stated family, or a target with no
        recorded family all return ``None``: absence of a recorded family is
        not a statement that the target lacks this one, so the historic
        routing stands (INV-02's conservative side). A near-miss year is
        deliberately untouched here -- this method only answers the
        "different year AND a different stated family" question, and the
        within-threshold tolerance by itself never routes anything.

        The stated-year difference is deliberately allowed to be small: this
        is the split direction, and the repo's rule for the irreversible
        direction (merging two real people) is that it may not lean on the
        drift tolerance (``_duplicate_merge_allowed``). A real person whose
        year drifts between documents AND whose family is first recorded in
        the later document can therefore be split into two nodes for a human
        to merge -- the safe direction, and the one the merge guard already
        requires.

        Rejoin before mint: an already-existing split-off identity stating
        exactly this year is returned through
        ``resolve_exact_birth_year_variant`` (the same exact-year evidence, no
        second variant scan of our own). Otherwise the suffix is the row's
        stated year in canonical form -- the same shape
        ``resolve_identity_suffix`` mints -- so repeat
        mentions of the same split person land on one node.

        ``exact_suffix_identity_route=False`` disables this with the rest of
        the M060/S03 routing (the field rollback): no identity is minted and
        no family evidence is consulted, restoring pre-M060 routing exactly.
        """
        if not self.exact_suffix_identity_route:
            return None
        stated_year = _extract_year(birth_year)
        if stated_year is None:
            return None
        key = person_identity_key(given, surname, variant_table)
        if not key.is_matchable:
            return None
        target_id = self._identity_index.get(
            (key.given, key.surname, _canonical_identity_suffix(identity_suffix)),
        )
        if target_id is None:
            return None
        target_year = _extract_year(self._people[target_id].birth_year)
        if target_year is None or target_year == stated_year:
            return None

        def member_keys(names: Iterable[tuple[str, str]]) -> set[tuple[str, str]]:
            keys: set[tuple[str, str]] = set()
            for member_given, member_surname in names:
                member_key = person_identity_key(
                    normalize_display_casing(member_given),
                    normalize_display_casing(member_surname),
                    variant_table,
                )
                if member_key.is_matchable:
                    keys.add((member_key.given, member_key.surname))
            return keys

        couple_keys = member_keys(couple_members) - {(key.given, key.surname)}
        if not couple_keys:
            return None
        recorded = self._recorded_family_keys(target_id, variant_table)
        if not recorded or (couple_keys & recorded):
            return None
        existing = self.resolve_exact_birth_year_variant(
            given, surname, variant_table, birth_year,
        )
        if existing is not None:
            return existing
        suffix = _canonical_identity_suffix(birth_year)
        logger.info(
            "[identity-family-split] %s states birth year %s with a family the "
            "identity it would otherwise join (b. %s) does not have; minting the "
            "distinct same-named identity %r instead of merging the families",
            self._people[target_id].display_name(), stated_year, target_year, suffix,
        )
        return suffix

    def _recorded_family_keys(
        self, person_id: str, variant_table: VariantTable,
    ) -> set[tuple[str, str]]:
        """The canonical name keys of every family member already recorded
        for one Person -- its parents, spouses and children.

        Used only by ``resolve_stated_family_identity_suffix`` to ask whether
        a record's stated family shares a member with what the join target
        already has. Read-only; the edge walks are the O(edges) reads
        ``spouses_of``/``children_of`` already document, acceptable because
        this runs only for a row that already passed the cheap
        year/different-target checks."""
        if person_id not in self._people:
            return set()
        member_ids = (
            set(self.parents_of(person_id))
            | set(self.spouses_of(person_id))
            | set(self.children_of(person_id))
        )
        keys: set[tuple[str, str]] = set()
        for member_id in member_ids:
            member = self._people.get(member_id)
            if member is None:
                continue
            member_key = person_identity_key(
                normalize_display_casing(member.primary_given),
                normalize_display_casing(member.primary_surname),
                variant_table,
            )
            if member_key.is_matchable:
                keys.add((member_key.given, member_key.surname))
        return keys

    def resolve_child_identity_suffix_for_parent_conflict(
        self, given: str, surname: str, variant_table: VariantTable,
        parent_id: str, birth_year: str | None, birth_place: str | None,
        parent_pair_ids: tuple[str, ...] | None = None,
        parent_pair_statements: tuple[ParentStatement, ...] | None = None,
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

        The split is bounded to one identity per (name, parent statement):
        an already-minted split-off identity whose recorded parent set
        equals the fact's pair is preferred and its suffix returned,
        otherwise the suffix is keyed on the statement set itself in
        statement mode (``_statement_identity_suffix`` -- a year-free
        digest, so two different same-named couples no longer collide) or
        on the parents' canonical names under the rollback. Either way
        repeat mentions rejoin the split and no recursive split can occur.

        M091/S02 makes the ENTRY GATE pair-atomic.  The historic gate is
        single-parent (``would_exceed_max_parents(existing_id, parent_id)``):
        a register row emits two facts about ONE child -- a father-side fact
        and a mother-side fact, each carrying the row's whole parent pair --
        and the father-side fact's own ``parent_id`` is already a recorded
        parent of the default identity, so the gate returned False and that
        fact kept the default identity while the mother-side fact (whose
        single parent was not recorded) split onto a pair-keyed identity.
        The row's couple therefore landed on two same-named child nodes
        (the ``parent_pair_scatter_pairs`` census, counter 19).  A COMPLETE
        fact pair (>= ``MAX_PARENTS_PER_CHILD`` distinct ids) that differs
        from the default identity's COMPLETE recorded parent set is itself
        the evidence, so it falls through to the pair-keyed split below even
        when the single ``parent_id`` is already recorded; an absent or
        incomplete pair (fewer than two distinct ids) keeps the single-parent
        gate and returns None, and so does a pair that names a parent set the
        default identity has only partly recorded -- there the row is
        completing the same child, not contradicting a completed couple.
        Both halves of one row's pair thus resolve to the SAME suffix,
        because both land on the pair/statement comparison that already keys
        the split -- no new comparison vocabulary (INV-02).

        M091/S03 makes the entry gate STATEMENT-atomic as well.  The
        resolved-ID pair is asymmetric across one register row's two facts:
        the co-parent cell can resolve on one fact and be withheld on the
        other (``co_parent_person`` None -> no ``parent_pair_ids``), so one
        fact fell through to the pair-keyed split while the other kept the
        default identity -- the residual scatter (docs/open_tasks.md
        section 109, "co-parent never resolved into the pair" and
        "complete id pair with incomplete statement pair").  The STATEMENT
        pair is symmetric: both facts carry the row's same two parent-cell
        names, so both build the same ``fact_parent_pair_statements``.  A
        COMPLETE stated pair that differs from the recorded statement pair
        therefore falls through to the statement-keyed split even when the
        resolved-ID pair is incomplete.  The gate still fires only against a
        COMPLETE recorded parent set (by statement when both sides carry
        one, else by node ids), so a complete stated pair completing a child
        that records fewer than two parents still merges -- it never mints a
        duplicate.  An absent or incomplete stated pair keeps the historic
        single-parent gate exactly, and the ``parent_statement_identity_guard``
        rollback keeps the pre-M068 node-id comparison when it is off.

        M068/S02 moves the pair comparison from node ids to parent
        STATEMENTS whenever both sides are complete: ``parent_pair_statements``
        is the record row's own reading of its two parent cells (canonical
        name + the row's stated birth year/place, built by
        ``build_parent_statement``), and the recorded side is the statement
        persisted on the child's parent edges at record time
        (``_recorded_parent_statements``) -- never re-derived from the
        parent nodes, which is exactly what drifted in the Alide failure
        (three re-reads resolved one row's parent names to three different
        node sets).  Equal statements are a node-only difference: the row
        says exactly what is already recorded, so no identity is minted
        (a name-free DEBUG line records the refusal and the caller's
        existing third-parent rejection + INV-03 note carries it).  Any
        incompleteness -- fewer than two matchable statements on either
        side, an edge recorded before statements were persisted, or the
        ``parent_statement_identity_guard`` rollback -- keeps the pre-M068
        node-id comparison exactly: absence of evidence must never become
        a refusal."""
        given = normalize_display_casing(given)
        surname = normalize_display_casing(surname)
        key = person_identity_key(given, surname, variant_table)
        existing_id = self._identity_index.get((key.given, key.surname, None))
        if existing_id is None:
            return None
        # Only ids that are actual Person nodes can form a pair: an id this
        # graph has never minted is not a resolved parent statement, so it
        # must shrink the pair (absence of evidence) instead of raising at
        # the name-key construction below.
        fact_pair = frozenset(
            pid for pid in (parent_pair_ids or ()) if pid in self._people
        )
        fact_statements = frozenset(parent_pair_statements or ())
        recorded_statements = (
            self._recorded_parent_statements(existing_id)
            if self.parent_statement_identity_guard
            else None
        )
        if not self.would_exceed_max_parents(existing_id, parent_id):
            # Pair-atomic gate (M091/S02, statement-atomic since M091/S03): a
            # complete stated pair that differs from the default identity's
            # COMPLETE recorded parent set is the row's own evidence of a
            # different family, even when the single parent id it is being
            # resolved against happens to already be recorded.  Without this,
            # one register row's father-side fact merges while its
            # mother-side fact splits, scattering the couple.  The statement
            # pair is the symmetric signal (both facts of one row build the
            # same one); the resolved-id pair is the fallback for the
            # pre-M068 edges and the guard-off rollback.  An absent or
            # incomplete pair is not a pair, and a partly recorded identity is
            # a child still missing a parent (the row completes it) rather
            # than one contradicting a recorded couple: both keep the historic
            # single-parent rejection exactly (absence of evidence, INV-02).
            id_pair_complete = len(fact_pair) >= MAX_PARENTS_PER_CHILD
            statement_pair_complete = (
                self.parent_statement_identity_guard
                and len(fact_statements) >= MAX_PARENTS_PER_CHILD
            )
            if not (id_pair_complete or statement_pair_complete):
                return None
            recorded_parents = self._recorded_parents(existing_id)
            if len(recorded_parents) < MAX_PARENTS_PER_CHILD:
                return None
            statements_comparable = (
                statement_pair_complete
                and recorded_statements is not None
                and len(recorded_statements) >= MAX_PARENTS_PER_CHILD
            )
            if statements_comparable:
                # Statement-vs-statement is the comparison whenever both
                # sides are complete; the node-id equality is only the
                # "states exactly what is recorded" case where nothing new
                # is stated at all (the vital tail below may still split on
                # the child's own differing birth data, as it always has).
                if (
                    fact_statements == recorded_statements
                    and id_pair_complete
                    and fact_pair == recorded_parents
                ):
                    return None
            elif id_pair_complete:
                if fact_pair == recorded_parents:
                    return None
            else:
                # A complete stated pair whose recorded side carries no
                # complete statement cannot be compared by statement, and an
                # incomplete id pair is not a pair: the historic single-parent
                # gate stands (absence of evidence, never a refusal).
                return None
        existing = self._people[existing_id]
        existing_year, new_year = _extract_year(existing.birth_year), _extract_year(birth_year)
        year_differs = existing_year is not None and new_year is not None and existing_year != new_year
        existing_place = normalize_place(existing.birth_place) if existing.birth_place else None
        new_place = normalize_place(birth_place) if birth_place else None
        place_differs = existing_place is not None and new_place is not None and existing_place != new_place

        # Statement mode needs BOTH sides complete: the fact must state two
        # matchable parent cells and the child's recorded edges must all
        # carry a statement.  Anything less cannot prove the rows agree, so
        # the pre-M068 node-id comparison runs unchanged (no refusal from
        # absence of evidence).
        statement_mode = (
            self.parent_statement_identity_guard
            and len(fact_statements) >= MAX_PARENTS_PER_CHILD
            and recorded_statements is not None
            and len(recorded_statements) >= MAX_PARENTS_PER_CHILD
        )
        pair_differs = False
        if statement_mode:
            if fact_statements != recorded_statements:
                pair_differs = True
            elif not (year_differs or place_differs):
                # Same statement, different node ids: the row states exactly
                # what is already recorded and only the duplicate node a
                # re-read resolved to differs -- no new identity.  Name-free
                # ledger line (INV-05); the caller's would_exceed_max_parents
                # rejection and its INV-03 note carry the refusal.
                logger.debug(
                    "[parent-statement] action=refuse-mint reason=node-only "
                    "person=%s parent=%s",
                    existing_id,
                    parent_id,
                )
                return None
        elif len(fact_pair) >= MAX_PARENTS_PER_CHILD:
            recorded = self._recorded_parents(existing_id)
            pair_differs = fact_pair != recorded

        if not (year_differs or place_differs or pair_differs):
            return None
        if pair_differs:
            # Bound the split to one identity per (name, parent pair): an
            # existing split-off identity already carrying exactly this
            # pair is the same child mentioned again, not a new one.  In
            # statement mode the match is statement-vs-statement; the
            # fallback keeps the node-id rejoin.  A statement-differing pair
            # with no complete id set (M091/S03) still mints the
            # statement-keyed identity: the statement pair is the row's
            # symmetric, name-derived evidence, and it is what makes both
            # facts of one register row resolve to the same child.
            for suffix, person in self._split_off_variants(key.given, key.surname):
                if statement_mode:
                    matched = (
                        self._recorded_parent_statements(person.id) == fact_statements
                    )
                else:
                    matched = self._recorded_parents(person.id) == fact_pair
                if matched:
                    return suffix
            # Key the split on the record's own STATEMENT (M068/S03) so two
            # different same-named couples -- same canonical parent names,
            # different stated birth data -- mint distinct identities instead
            # of colliding on a name-only suffix.  The token is a year-free
            # digest (``_statement_identity_suffix``): stated years must
            # never reach the suffix because ``_canonical_identity_suffix``
            # reads a 3-4 digit run as a birth year.  The pre-S03 name-only
            # suffix (the registers' "register-parents ..." vocabulary) stays
            # the rollback: ``parent_statement_identity_guard`` off never
            # gets here in statement mode and keeps the name key exactly.
            if statement_mode:
                return _statement_identity_suffix(fact_statements)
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

    def record_parent_cell_sex(
        self, parent_id: str, sex: str, fact_source: FactSource,
    ) -> None:
        """Record the labelled column's sex for one parent (D-14) with the
        row it came from, to be applied by ``reconcile_family_consistency``
        after the parent-cell shift repair (sub-pass 5c). The crawl calls
        this for every parent-child fact whose row states the parent's sex;
        the apply pass fills only a still-unsexed parent, so a cell the
        repair already re-attributed -- or deliberately left ambiguous -- is
        never overwritten. The fact source rides along so the applied sex
        keeps its citation (R015/R016) instead of exporting as a
        source-less value."""
        if sex in ("M", "F"):
            self._parent_cell_sex_claims.append((parent_id, sex, fact_source))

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
        the review index). No identity index entry is touched. The withheld
        pair is remembered (``_withheld_parent_child_pairs``) so the
        death-before-family pass does not read its absence as a complete
        family (M097/S05/R192)."""
        removed = 0
        for a, b in ((person_a_id, person_b_id), (person_b_id, person_a_id)):
            for key, data in list(self.g.get_edge_data(a, b, default={}).items()):
                if data["rel"].type != rel_type:
                    continue
                self.g.remove_edge(a, b, key=key)
                removed += 1
                if data["rel"].type == "parent-child":
                    # Keep the fact that this edge existed and was withheld:
                    # the death-before-family pass must not read the removed
                    # edge as "no family event here" (M097/S05/R192).
                    self._withheld_parent_child_pairs.add(
                        (data["rel"].person_a, data["rel"].person_b),
                    )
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

    def _record_statement(
        self,
        person: "Person",
        field_name: str,
        value: object,
        new_source: "FactSource | None",
    ) -> "FactStatement":
        """Append one arriving document's claim to the person's statement
        store (M065/S01, D195).

        Called before the merge's winner policy runs, so a value that
        loses -- a less precise date, a conflicting place, a losing
        plurality challenger, a split identity's rejected place -- is
        still recorded with the document that stated it.  Appending never
        moves the winner; the caller points the field separately and only
        when today's policy would have stored that value.

        The statement's value is the spelling the field itself stores:
        places use their canonical naming (the same `canonical_place` the
        first-set write applies), every other field its raw value.  A
        claim arriving without a `FactSource` is recorded source-less
        (empty `document_url`), exactly the provenance-less copy
        semantics today's write had.
        """
        if field_name in _PLACE_FIELDS:
            model_value = canonical_place(value)
            if not model_value:
                model_value = value
        else:
            model_value = value
        document_url = new_source.document_url if new_source is not None else ""
        evidence = (new_source,) if new_source is not None else ()
        return person._append_statement(
            field_name,
            model_value,
            document_url=document_url,
            evidence=evidence,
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
        # The challenger's own statement: merge_person_attrs appended it
        # before calling here, so this resolves the recorded claim rather
        # than minting a second one.  A caller that reached here without
        # that append still gets a correct record through the same helper.
        challenger_statement = self._record_statement(
            person, field_name, new_value, new_source
        )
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
                person._set_winner(field_name, challenger_statement.statement_id)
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
            person._set_winner(field_name, challenger_statement.statement_id)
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
            if field_name not in STATEMENT_FIELDS:
                # A plain scalar beside the derived vitals (today only
                # death_kind, which duplicates death_context.kind). It has
                # no statement store and keeps today's first-set
                # assignment; a second value never overwrote it anyway
                # (its label is absent from _CONFLICT_FIELD_LABELS, so the
                # conflict/plurality branches below produce nothing).
                if not existing:
                    setattr(person, field_name, value)
                continue
            # M065/S01: record the arriving document's claim before the
            # winner policy runs, so a value that loses -- a less precise
            # date, a conflicting place, a losing plurality challenger, a
            # split identity's rejected place -- stays on the record with
            # the document that stated it (D195). Appending never moves
            # the winner; the branches below do, exactly where today's
            # write happened.
            incoming = self._record_statement(
                person, field_name, value, new_source
            )
            if not existing:
                # Places are stored under their canonical naming (the
                # first-listed spelling from the curated place groups), so
                # the export names a village the way the reviewed list
                # declares it -- _record_statement appended exactly that
                # spelling as the winner's value. Person names are NOT
                # canonicalized here: they keep their source spelling.
                if field_name in _PLACE_FIELDS:
                    note = _place_merge_note(field_name, value)
                    if note and note not in person.notes:
                        person.notes.append(note)
                person._set_winner(field_name, incoming.statement_id)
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
                person._set_winner(field_name, incoming.statement_id)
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
        # M073/S02: the marriage-year projection is keyed on this counter.
        self._marriage_version += 1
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
        if the edge is fine to add.

        Deliberately says nothing about the two parents' recorded sexes.
        A same-sex pair can be a genuinely conflicting pair, but it can
        equally be one parent whose cell was shifted (M076/S02), and that
        is only decidable from the documents the whole graph holds -- so
        the check lives in :meth:`_withhold_same_sex_parent_edges`, after
        the cell-shift repair has had its chance."""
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

    def relationship_from_evidence(
        self,
        person_a_id: str,
        person_b_id: str,
        rel_type: RelationType,
        document_url: str,
        pattern_name: str,
    ) -> Relationship | None:
        """The edge this exact evidence already produced, or None.

        :meth:`add_relationship` treats a re-emitted claim as the same edge
        when the endpoints, type, document and pattern all match, so a
        re-crawl (or a re-applied review decision) never duplicates one
        source claim.  This is that dedup predicate, exposed so a caller can
        tell "would add a new edge" from "already recorded" *before*
        mutating the graph (M055/S05/T02: the accepted-candidate pass is
        idempotent by construction, and reports which case it hit).  Like
        ``add_relationship``, the lookup is direction-sensitive for
        parent-child edges and endpoint-order-sensitive for the symmetric
        kinds -- callers pass the pair exactly as :func:`build_relationship`
        canonicalized it.
        """
        for _, data in self.g.get_edge_data(person_a_id, person_b_id, default={}).items():
            existing: Relationship = data["rel"]
            if (
                existing.type == rel_type
                and existing.evidence.document_url == document_url
                and existing.evidence.pattern_name == pattern_name
            ):
                return existing
        return None

    def recorded_marriage(
        self, person_a_id: str, person_b_id: str
    ) -> tuple[str | None, str | None] | None:
        """The ``(year, place)`` recorded for this pair, or None.

        Reads the same pair-keyed store :meth:`record_marriage` writes.  A
        review candidate applied after the crawl can therefore run
        ``sanity.check_marriage`` against a marriage an earlier document
        already established -- exactly what the crawl's own spouse loop
        does through its ``marriage_by_pair`` index (M055/S05/T02).

        Pair order is irrelevant (the key is a frozenset); an unrecorded
        pair returns None rather than an empty tuple, so "no marriage"
        never looks like "a marriage with no data".
        """
        return self._marriages.get(frozenset({person_a_id, person_b_id}))

    def defer_parent_child_claim(self, rel: Relationship, note: str) -> None:
        """Keep a parent-child claim refused only on the parent's currently
        recorded death (M081/S03).

        ``reconcile_family_consistency`` consumes these claims after
        ``_retract_death_contradicted_by_family``: a retracted (or contested)
        death makes the edge admissible again, and the exact edge is
        re-added. Deduped on the edge's own evidence identity so re-reading
        one document cannot stack copies.
        """
        if rel.type != "parent-child" or rel.person_a == rel.person_b:
            return
        key = (
            rel.person_a, rel.person_b,
            rel.evidence.document_url, rel.evidence.pattern_name,
        )
        for claim in self._deferred_parent_child_claims:
            existing = claim.relationship
            if (
                existing.person_a, existing.person_b,
                existing.evidence.document_url, existing.evidence.pattern_name,
            ) == key:
                return
        self._deferred_parent_child_claims.append(
            DeferredParentChildClaim(relationship=rel, note=note)
        )

    def add_relationship(self, rel: Relationship) -> None:
        if self.relationship_from_evidence(
            rel.person_a, rel.person_b, rel.type,
            rel.evidence.document_url, rel.evidence.pattern_name,
        ) is not None:
            return  # already recorded from this exact evidence
        undirected = rel.type in ("spouse", "sibling")
        self.g.add_edge(rel.person_a, rel.person_b, rel=rel, undirected=undirected)
        if rel.type == "parent-child":
            # A re-added edge is recorded again, so its earlier withhold is no
            # longer "missing family evidence" for the death-fact pass.
            self._withheld_parent_child_pairs.discard(
                (rel.person_a, rel.person_b),
            )
            self._parent_child_graph.add_edge(
                rel.person_a, rel.person_b,
                parent_statement=rel.parent_statement,
            )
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

    def _family_parent_groups(
        self,
        parent_edges: list[tuple[str, str | None]],
        spouse_pairs: dict[frozenset[str], float],
    ) -> list[set[str]]:
        """The parent sets one child may appear under in ``families()``.

        M097/S02 (R189): an inferred family may only connect a father cell and
        a mother cell that co-occur in the same source scope -- one register
        row, or one family-sheet block -- or that the graph already records as
        spouses. ``parent_edges`` carries each recorded parent of this child
        with the scope its edge was quoted from; a child reached through two
        different rows therefore yields one group per row instead of one
        union, so no FAM pairs the row-A father with the row-B mother.

        Fail-open boundaries: a single parent, a child whose parents all share
        one scope (the ordinary same-row/same-sheet shape), and a child with
        any edge that carries no scope at all (no row identity -- absence of a
        second scope is not evidence of a different row) keep the pre-M097
        single group. With ``cross_row_family_guard`` False the pre-M097 union
        is restored exactly.
        """
        parent_ids = {parent_id for parent_id, _ in parent_edges}
        if (
            not self.cross_row_family_guard
            or len(parent_ids) < 2
            or any(scope is None for _, scope in parent_edges)
        ):
            return [set(parent_ids)]

        # Union parents quoted from the same scope, and parents the graph
        # already records as spouses. The marriage is independent evidence of
        # the pair, so the cross-row rule must not dissolve a recorded couple
        # whose two parent edges simply arrived from different documents.
        by_scope: dict[str, set[str]] = {}
        for parent_id, scope in parent_edges:
            # ``scope`` is non-None here (guarded above); ``or ""`` keeps the
            # loop total without a production assert.
            by_scope.setdefault(scope or "", set()).add(parent_id)

        order = sorted(parent_ids, key=lambda pid: int(pid[1:]))
        index = {pid: i for i, pid in enumerate(order)}
        uf = list(range(len(order)))

        def find(x: int) -> int:
            while uf[x] != x:
                uf[x] = uf[uf[x]]
                x = uf[x]
            return x

        def union(a: int, b: int) -> None:
            root_a, root_b = find(a), find(b)
            if root_a != root_b:
                uf[root_b] = root_a

        for scope_parents in by_scope.values():
            scope_order = sorted(scope_parents, key=lambda pid: int(pid[1:]))
            for other in scope_order[1:]:
                union(index[scope_order[0]], index[other])
        for i, first in enumerate(order):
            for second in order[i + 1:]:
                if frozenset({first, second}) in spouse_pairs:
                    union(index[first], index[second])

        groups: dict[int, set[str]] = {}
        for parent_id in order:
            groups.setdefault(find(index[parent_id]), set()).add(parent_id)
        return list(groups.values())

    def families(self, min_confidence: float = 0.0) -> list[FamilyGroup]:
        """Derive FAM-shaped groups from spouse and parent-child edges at
        or above ``min_confidence``. Single-parent and childless-couple
        groups are valid; sibling-only relationships (no shared parent)
        cannot become a structural FAM and are left to NOTE cross-refs."""
        spouse_pairs: dict[frozenset[str], float] = {}
        parent_child: list[tuple[str, str, float, str | None]] = []

        for rel in self.relationships():
            if rel.confidence < min_confidence:
                continue
            if rel.type == "spouse":
                key = frozenset({rel.person_a, rel.person_b})
                spouse_pairs[key] = max(spouse_pairs.get(key, 0.0), rel.confidence)
            elif rel.type == "parent-child":
                # The source scope (register row / family-sheet block) the
                # edge was quoted from. Two parent edges of one child share it
                # only when one row states both cells; the M097/S02 cross-row
                # guard below reads it to refuse pairing cells from different
                # rows. The row's own text IS its identity here -- the same
                # text restated by another document states the same row, and
                # an empty snippet is an honest gap, never a scope.
                snippet = rel.evidence.snippet_text
                scope = snippet if snippet else None
                parent_child.append(
                    (rel.person_a, rel.person_b, rel.confidence, scope)
                )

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

        # index children by their set of known parents, keeping each parent
        # edge's source scope for the M097/S02 cross-row grouping rule.
        parent_edges: dict[str, list[tuple[str, str | None]]] = {}
        child_confidence: dict[tuple[str, str], float] = {}
        for parent_id, child_id, confidence, scope in parent_child:
            parent_edges.setdefault(child_id, []).append((parent_id, scope))
            previous = child_confidence.get((parent_id, child_id))
            if previous is None or confidence > previous:
                child_confidence[(parent_id, child_id)] = confidence

        for child_id, edges in parent_edges.items():
            for parents in self._family_parent_groups(edges, spouse_pairs):
                key = frozenset(parents)
                confs = [child_confidence[(p, child_id)] for p in parents]
                note = None
                if len(parents) == 2 and key not in spouse_pairs:
                    note = (
                        "inferred family grouping: no direct spousal evidence "
                        "between parents"
                    )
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
                if _same_identity_name(self._people[a], self._people[b], _shipped_variant_table()):
                    # Two co-parents that resolve to ONE canonical name are
                    # almost certainly a single person the identity machinery
                    # split (INV-02, e.g. a birth-data disagreement), not a
                    # couple. Grouping them as HUSB+WIFE would export "X
                    # married to X" -- a union no source states. GEDCOM offers
                    # exactly one HUSB and one WIFE slot, so keep only the
                    # lower-id parent in a parent slot; the other Person and
                    # its parent-child edge stay in the graph (a FAM is a
                    # projection), and the name-free note points a reviewer at
                    # the split. This branch sits first so the same-sex / no-sex
                    # keep-and-flag shapes below are untouched.
                    group.husb_id, group.wife_id = a, None
                    group.notes.append(
                        "Both recorded parents resolve to the same canonical name -- almost "
                        "certainly one person split into two identities (INV-02), not a "
                        "couple. Only one parent is written to this FAM; verify the split "
                        "against the source documents."
                    )
                elif sex_a and sex_a == sex_b:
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
                # E3 (M077/S03, narrow): a known-sex parent must never land
                # in the wrong slot just because the other parent's sex is
                # unrecorded. If the lower-id parent is female, or the
                # higher-id parent is male, the known sex owns its slot and
                # the unknown (or opposite) sex takes the other. This fixes
                # the "male-as-wife" shape (e.g. a father M + a no-sex
                # co-parent) without changing the same-sex / no-sex
                # keep-and-flag branches above.
                elif sex_a == "F" or sex_b == "M":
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
        topology or identity, so no memo bump is needed.

        M073/S01: answered from the shared family index (one O(E) walk for
        the whole graph, keyed on ``_topology_version``) instead of scanning
        every relationship per call -- the O(n x e) shape the post-crawl
        passes paid. The index keeps one entry per relationship ROW, so the
        duplicate-evidence rows that the index's own consumers dedupe
        deliberately are collapsed here: this method has always returned
        distinct ids, and the set preserves that exactly."""
        return sorted(
            set(self._family_index()[0].get(person_id, ())),
            key=lambda pid: int(pid[1:]),
        )

    def children_of(self, person_id: str) -> list[str]:
        """The child person_ids of ``person_id`` via parent-child edges
        (which always point parent -> child, see build_relationship), in
        deterministic numeric-id order. Read-only -- no memo bump needed.

        M073/S01: answered from the shared family index, deduplicated to the
        distinct-id contract this method has always had (see
        ``spouses_of``)."""
        return sorted(
            set(self._family_index()[1].get(person_id, ())),
            key=lambda pid: int(pid[1:]),
        )

    def parents_of(self, person_id: str) -> list[str]:
        """The parent person_ids of ``person_id`` via parent-child edges,
        in deterministic numeric-id order. The inverse of ``children_of``;
        read-only, so no memo bump is needed.

        M073/S01: answered from the shared family index's parents half, so
        all three per-person family helpers read one O(E) build.
        ``_recorded_parents`` (the statement-bearing ``_parent_child_graph``
        read the identity guards use) remains the canonical source for those
        guards; this method and that one are pinned to agree by
        ``tests/test_graph_adjacency_index.py``."""
        return sorted(
            set(self._family_index()[2].get(person_id, ())),
            key=lambda pid: int(pid[1:]),
        )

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

    def death_row_corroborates_identity(
        self,
        person_id: str,
        *,
        origin_place: str | None = None,
        stated_birth_year: str | None = None,
        stated_birth_place: str | None = None,
        parent_cell_names: tuple[tuple[str, str], ...] = (),
        variant_table: VariantTable,
    ) -> bool:
        """Does this recorded identity POSITIVELY corroborate a death row
        that names only this person's name (M094/S01 T02, R165)?

        A columnar death register states the deceased's name and event, but
        its ``Birthplace``/``Born`` column states the person's ORIGIN, not a
        birth datum of the row's own subject (``registers.py``). Name alone
        cannot choose between two same-named identities -- the 28 Dec 1864
        Poland-born death of the b.1809 father landed on his b.1844 Neu
        Arcis son -- so a death row may only attach where a separate
        statement corroborates it. Three channels, each a positive,
        equality-only comparison in the machinery's own vocabulary (INV-02:
        no similarity, no edit distance, no phonetic key):

        * ``origin_place``: the row's stated origin equals this identity's
          recorded ``birth_place`` after ``normalize_place`` (both stated).
          This is the register's origin column: a b.1809 Polen father's
          recorded birth place names the same origin the 1864 row states.
        * ``stated_birth_year`` / ``stated_birth_place``: the row's own
          stated birth data positively agrees with this identity's recorded
          birth data by ``_fact_positively_agrees_with_variant`` -- every
          both-stated pair conflict-free and at least one pair EQUAL. A
          missing side is silence, never agreement.
        * ``parent_cell_names``: a name the row's parent cells state
          resolves (``person_identity_key`` + variant table) to one of this
          identity's recorded parents (``parents_of``). The record's own
          parentage is the structural statement that the row is this family's
          person.

        Any one channel is enough; none is required (a row with no
        corroborating signal at all -- the 1973 Portland GEDLIST class --
        corroborates nobody). The predicate is deliberately generic: it
        decides whether THIS identity is corroborated, not whether a death
        should be merged, so the caller owns all death-specific policy. It
        is read-only: no identity, statement or memo changes.
        """
        person = self._people.get(person_id)
        if person is None:
            return False
        if (
            origin_place
            and person.birth_place
            and normalize_place(origin_place) == normalize_place(person.birth_place)
        ):
            return True
        if (stated_birth_year or stated_birth_place) and (
            _fact_positively_agrees_with_variant(
                person, stated_birth_year, stated_birth_place,
            )
        ):
            return True
        if parent_cell_names:
            recorded: set[tuple[str, str]] = set()
            for parent_id in self.parents_of(person_id):
                parent = self._people.get(parent_id)
                if parent is None:
                    continue
                key = person_identity_key(
                    normalize_display_casing(parent.primary_given),
                    normalize_display_casing(parent.primary_surname),
                    variant_table,
                )
                if key.is_matchable:
                    recorded.add((key.given, key.surname))
            if recorded:
                for given, surname in parent_cell_names:
                    key = person_identity_key(
                        normalize_display_casing(given),
                        normalize_display_casing(surname),
                        variant_table,
                    )
                    if key.is_matchable and (key.given, key.surname) in recorded:
                        return True
        return False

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

    def _ancestor_ids(self, person_id: str) -> set[str]:
        """Every recorded ancestor of ``person_id`` via parent-child edges.

        An iterative walk with a ``seen`` set, not recursion: the
        parent-child graph can hold a cycle (a withheld edge still reaches an
        imported family), and a crawl must not hang on a malformed corpus.
        Read-only -- the caller only asks a question."""
        seen: set[str] = set()
        stack = [person_id]
        while stack:
            current = stack.pop()
            if not self._parent_child_graph.has_node(current):
                continue
            for parent_id in self._parent_child_graph.predecessors(current):
                if parent_id in seen:
                    continue
                seen.add(parent_id)
                stack.append(parent_id)
        return seen

    def _are_ancestor_descendant(self, left_id: str, right_id: str) -> bool:
        """True when one id is a recorded ancestor of the other.

        Structural, never name-based: the marriage guard's only
        disambiguating signal is that the two same-surname spouses stand in
        different generations of one family (M069)."""
        return (
            left_id in self._ancestor_ids(right_id)
            or right_id in self._ancestor_ids(left_id)
        )

    def spouse_generation_conflict(
        self,
        person_id: str,
        candidate_spouse_id: str,
        candidate_marriage_year: str | None = None,
    ) -> str | None:
        """The father/son same-surname collision reason, or None.

        ``person_id`` is the person whose two marriages collide,
        ``candidate_spouse_id`` the spouse a marriage is about to be
        recorded for, and ``candidate_marriage_year`` that marriage's stated
        year (when omitted, the year already recorded for the pair is used --
        the review-apply path records the marriage first). A conflict needs
        all three signals from the sources themselves:

        * ``candidate_spouse_id`` and one already recorded spouse share one
          canonical surname (``normalize_name`` -- casefolded and
          punctuation-folded, never edit distance; INV-02 forbids a
          similarity guess),
        * those two spouses are ancestor and descendant of each other in the
          parent-child graph, and
        * both marriages state a year and those years are within
          ``MAX_SPOUSE_GENERATION_YEAR_DELTA``.

        That shape is one marriage register event whose groom resolved by
        name-only matching to the wrong generation -- a father instead of his
        son -- so the second union is not a marriage at all (M069). Serial
        remarriage years apart, a missing year on either side, an unrelated
        same-surname pair, and a different-surname pair all return None: the
        ordinary paths must stay untouched.

        Read-only: it never mutates the graph, adds a note or bumps a memo.
        INV-03 lives in the caller, which withholds the edge and keeps both
        Person nodes."""
        found = self._spouse_generation_conflict_pair(
            person_id, candidate_spouse_id, candidate_marriage_year,
        )
        return None if found is None else found[1]

    def spouse_generation_conflict_spouse(
        self,
        person_id: str,
        candidate_spouse_id: str,
        candidate_marriage_year: str | None = None,
    ) -> str | None:
        """The already recorded spouse :meth:`spouse_generation_conflict`
        flags, or None.

        Same predicate, same signals, same read-only guarantee -- the id is
        separated out because the crawl's withhold guard puts its INV-03
        note on all three nodes involved (the bride, the candidate groom and
        the groom already recorded), and only the predicate knows which
        existing spouse is the colliding one. Callers that only need the
        reviewable reason call :meth:`spouse_generation_conflict`."""
        found = self._spouse_generation_conflict_pair(
            person_id, candidate_spouse_id, candidate_marriage_year,
        )
        return None if found is None else found[0]

    def _spouse_generation_conflict_pair(
        self,
        person_id: str,
        candidate_spouse_id: str,
        candidate_marriage_year: str | None = None,
    ) -> tuple[str, str] | None:
        """``(existing_spouse_id, reason)`` for the collision, or None.

        The one implementation behind both public predicates; keep the
        wording here so the reason and the id can never disagree."""
        person = self._people.get(person_id)
        candidate = self._people.get(candidate_spouse_id)
        if person is None or candidate is None or person_id == candidate_spouse_id:
            return None
        if candidate_marriage_year is None:
            recorded = self.recorded_marriage(person_id, candidate_spouse_id)
            candidate_marriage_year = recorded[0] if recorded is not None else None
        candidate_year = _extract_year(candidate_marriage_year)
        if candidate_year is None:
            return None
        candidate_surname = normalize_name(candidate.primary_surname)
        if not candidate_surname:
            return None
        for existing_spouse_id in self.spouses_of(person_id):
            if existing_spouse_id == candidate_spouse_id:
                continue
            existing = self._people.get(existing_spouse_id)
            if existing is None:
                continue
            if normalize_name(existing.primary_surname) != candidate_surname:
                continue
            if not self._are_ancestor_descendant(existing_spouse_id, candidate_spouse_id):
                continue
            recorded = self.recorded_marriage(person_id, existing_spouse_id)
            existing_year = _extract_year(recorded[0] if recorded is not None else None)
            if existing_year is None:
                continue
            if abs(existing_year - candidate_year) > MAX_SPOUSE_GENERATION_YEAR_DELTA:
                continue
            return existing_spouse_id, (
                f"{candidate.display_name()} and {existing.display_name()} share the "
                f"surname {candidate.primary_surname!r}, are ancestor and descendant "
                f"of each other, and both marriages are dated "
                f"{candidate_year} and {existing_year} (within "
                f"{MAX_SPOUSE_GENERATION_YEAR_DELTA} year) -- one marriage register "
                "event whose groom resolved to the wrong generation, not a second "
                "marriage"
            )
        return None

    def withhold_spouse_generation_collisions(
        self,
    ) -> list[tuple[str, str, str, str]]:
        """Surviving father/son collisions over the finished parent-child graph.

        Each item is ``(bride_id, phantom_groom_id, standing_groom_id, reason)``
        and the phantom marriage has already been removed from ``_marriages``.

        The record-time guard asks ancestor/descendant before the crawl has
        finished resolving pair-specific identities, so a collision whose
        parent edge is only finalized later (in
        ``reconcile_family_consistency``) escapes it: the phantom marriage
        fact is recorded but its spouse edge is never added, and the census
        still counts ``would_withhold``. This pass re-runs the exact same
        predicate over the finished graph -- for each recorded marriage, the
        groom that collides with a standing spouse edge is the phantom -- and
        removes that phantom marriage, keeping every person node (INV-03)
        and never guessing by name (INV-02). Returns [] when the guard is
        rolled back (``--no-spouse-generation-conflict``).
        """
        if not self.spouse_generation_conflict_guard:
            return []
        withheld: list[tuple[str, str, str, str]] = []
        for person_a, person_b, _year, _place, _sources in self.recorded_marriages():
            for person_id, candidate_id in (
                (person_a, person_b),
                (person_b, person_a),
            ):
                reason = self.spouse_generation_conflict(person_id, candidate_id)
                if reason is None:
                    continue
                standing = self.spouse_generation_conflict_spouse(
                    person_id, candidate_id,
                ) or ""
                key = frozenset({person_id, candidate_id})
                self._marriages.pop(key, None)
                self._marriage_provenance.pop(key, None)
                withheld.append((person_id, candidate_id, standing, reason))
                break
        return withheld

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

    def split_fused_spouses(
        self, variant_table: VariantTable | None = None,
    ) -> int:
        """Split every person linked to spouses with conflicting birth
        years into one identity per conflict-free spouse cluster, and
        re-attribute a foreign cluster to a same-named descendant when
        its birth data positively agrees with that descendant.

        The fused-spouse defect (docs/open_tasks.md "Second instance of
        the same defect, more severe (a fused spouse)"): name-only
        identity matching (INV-02) merges two *different* same-named
        people -- e.g. two same-named people of different generations --
        into one Person node, each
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
        identity. A person whose spouses are all compatible (or carry no
        year) keeps one identity -- that is the ordinary remarriage
        case, which must not be split.

        Every additional cluster is handled conservatively in two steps:

        - RE-ATTRIBUTION (docs/open_tasks.md section 86). When the cluster
          is FOREIGN to the current identity -- every spouse in it that
          states a birth year conflicts with the identity's own stated
          birth year -- and EXACTLY ONE same-named descendant states a
          birth year that positively agrees with the cluster's stated
          years, the cluster's spouse edge (and the children whose
          co-parent sits in the cluster) is re-pointed onto that existing
          descendant. That is the measured patriarch/son/grandson shape:
          the foreign edges belong to the same-named son and grandson,
          which already exist as their own nodes, so no second node with
          the same ``stable_id`` is minted. The gate is positive birth
          agreement on both sides, never a name guess: a missing year on
          either side is silence, a stated disagreement disqualifies the
          candidate, and zero or two+ agreeing candidates fall back to the
          split below (the same conservative rule
          ``resolve_identity_suffix`` uses for rejoining a split-off
          variant).

        - SPLIT (M035/S01, unchanged fallback). Otherwise the cluster is
          split off onto a fresh Person (_split_off_spouse_cluster) that
          re-routes that cluster's spouse edges and the children whose
          co-parent sits in the cluster.

        Returns the number of NEW identities created; a re-attribution
        creates none and is instead observable as one name-free DEBUG
        ``[fused-spouse]`` ledger line per re-attributed cluster. Idempotent:
        a second call finds no remaining conflicting-spouse person and
        returns 0. The snapshot of person ids is taken up front, because
        each split-off identity holds exactly one conflict-free cluster
        and so can never itself need a further split.

        D085: a split bumps _identity_version once (the new Person) and
        _topology_version once per split (the edge moves), via
        _split_off_spouse_cluster; a re-attribution creates no Person but
        bumps _topology_version once per cluster whose edges moved.

        ``variant_table`` only widens the same-name comparison through the
        curated surname/given-name groups (an INV-02-sanctioned identity
        route, never a similarity measure). Without it the comparison is
        exact normalized-name equality; either way the birth-agreement gate
        still decides."""
        splits = 0
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            spouse_ids = self.spouses_of(person_id)
            if len(spouse_ids) < 2:
                continue
            clusters = _cluster_spouses_by_birth(self, spouse_ids)
            if len(clusters) < 2:
                continue
            # Computed once per person, BEFORE any edge moves: the candidate
            # descendants are the same-named people already reachable
            # downward from this identity in the graph as crawled.
            descendants: set[str] | None = None
            for cluster in clusters[1:]:
                if descendants is None:
                    # ``descendants_of`` walks the parent-child-only graph,
                    # which only holds nodes that carry at least one such
                    # edge; a person with none has no descendants to offer
                    # and must not raise (NetworkXError on an absent node).
                    descendants = (
                        self.descendants_of([person_id])
                        if person_id in self._parent_child_graph
                        else set()
                    )
                target_id = self._foreign_spouse_cluster_target(
                    person_id, cluster, descendants, variant_table,
                )
                if target_id is not None:
                    moved = self._reattribute_spouse_cluster(
                        person_id, target_id, cluster,
                    )
                    logger.debug(
                        "[fused-spouse] action=reattribute person=%s target=%s "
                        "spouses=%d children=%d",
                        person_id, target_id, moved[0], moved[1],
                    )
                    continue
                self._split_off_spouse_cluster(person_id, cluster)
                splits += 1
        return splits

    def _foreign_spouse_cluster_target(
        self,
        person_id: str,
        spouse_cluster: list[str],
        descendants: set[str],
        variant_table: VariantTable | None = None,
    ) -> str | None:
        """The one same-named descendant this foreign spouse cluster
        belongs to, or None when the evidence is not positive and unique.

        Three gates, all read-only, in order:

        1. FOREIGN TO THE CURRENT IDENTITY: the identity must state its own
           birth year, and EVERY stated spouse year in the cluster must
           conflict with it (more than CONFLICTING_YEAR_GAP_THRESHOLD
           apart). A no-year spouse is silence, so a cluster holding only
           no-year spouses is never re-attributed. This is what keeps an
           ordinary second marriage at home.
        2. SAME NAME: the candidate's normalized given+surname key equals
           the identity's (variant-table-resolved when a table is given).
           A name match alone never routes anything -- it only selects the
           candidates the birth gate then judges.
        3. POSITIVE, UNIQUE BIRTH AGREEMENT: the candidate must state a
           birth year that agrees with every stated cluster year (within
           CONFLICTING_YEAR_GAP_THRESHOLD, a plausible spousal generation
           gap). Missing data on either side is silence, never agreement.
           Exactly one candidate must agree; zero or two+ stay conservative
           (INV-02: leaving a same-stable_id duplicate for a human is the
           lesser evil).

        The candidate must not be one of the cluster's own spouses, must
        not already be spouse-linked to the identity, and must be a
        descendant in the graph (``descendants``), which is the shape the
        measured defect takes: the fused node is the patriarch and the
        foreign edges belong to his same-named son and grandson."""
        person = self._people.get(person_id)
        if person is None or _extract_year(person.birth_year) is None:
            return None
        stated_cluster_years = [
            self._people[spouse_id].birth_year
            for spouse_id in spouse_cluster
            if spouse_id in self._people
            and _extract_year(self._people[spouse_id].birth_year) is not None
        ]
        if not stated_cluster_years:
            return None
        if not all(
            _spouse_years_conflict(person.birth_year, spouse_year)
            for spouse_year in stated_cluster_years
        ):
            return None

        cluster_ids = set(spouse_cluster)
        agreeing: list[str] = []
        for candidate_id in sorted(
            descendants, key=lambda pid: int(pid[1:]),
        ):
            candidate = self._people.get(candidate_id)
            if candidate is None or candidate_id in cluster_ids:
                continue
            if not _same_identity_name(person, candidate, variant_table):
                continue
            if "spouse" in self.relation_types_between(person_id, candidate_id):
                continue
            if all(
                _spouse_year_positively_agrees_with(
                    spouse_year, candidate.birth_year,
                )
                for spouse_year in stated_cluster_years
            ):
                agreeing.append(candidate_id)
        if len(agreeing) != 1:
            return None
        return agreeing[0]

    def _reattribute_spouse_cluster(
        self, person_id: str, target_id: str, spouse_cluster: list[str],
    ) -> tuple[int, int]:
        """Move a foreign spouse cluster off a fused identity and onto an
        EXISTING same-named descendant, instead of minting a new Person
        that would carry the same ``stable_id`` as the original.

        The spouse edges (with their recorded marriage and provenance)
        are re-pointed exactly as ``_split_off_spouse_cluster`` does, but
        the destination is an already-crawled descendant, so the identity
        count does not grow and the duplicate-``stable_id`` census stops
        seeing a fused-spouse cluster. Children whose co-parent sits in the
        cluster follow only when that does not duplicate an edge the target
        already records and cannot create a parent-child cycle (the
        descendant may itself be one of those children, and moving that
        edge would make it its own child). Every person node is kept
        (INV-03): the original simply loses the foreign edges.

        Returns ``(spouse_edges_moved, child_edges_moved)`` for the caller's
        name-free ledger line. Bumps _topology_version once when any edge
        moved; no _identity_version bump -- no Person is created."""
        moved_spouses = 0
        moved_children = 0
        changed = False
        for spouse_id in spouse_cluster:
            if "spouse" in self.relation_types_between(target_id, spouse_id):
                # The target already holds this union: drop the fused copy
                # rather than add a parallel evidence row, and let the
                # destination keep its own recorded marriage data.
                self._drop_spouse_edges(person_id, spouse_id)
                self._move_marriage(person_id, target_id, spouse_id)
                changed = True
                continue
            self._move_spouse_edges(person_id, target_id, spouse_id)
            moved_spouses += 1

        spouse_set = set(spouse_cluster)
        cycle_checked: dict[str, bool] = {}
        for child_id in self.children_of(person_id):
            if child_id == target_id:
                continue
            co_parents = (
                set(self._parent_child_graph.predecessors(child_id)) - {person_id}
            )
            if not (co_parents & spouse_set):
                continue
            if self._parent_child_graph.has_edge(target_id, child_id):
                # The target already records this child; drop the fused copy
                # instead of adding a parallel parent-child row.
                self._drop_child_edge(person_id, child_id)
                changed = True
                continue
            if child_id not in cycle_checked:
                cycle_checked[child_id] = nx.has_path(
                    self._parent_child_graph, child_id, target_id,
                )
            if cycle_checked[child_id]:
                continue
            self._move_child_edge(person_id, target_id, child_id)
            moved_children += 1

        if moved_spouses or moved_children:
            changed = True
        if changed:
            self._topology_version += 1
        return moved_spouses, moved_children

    def _drop_spouse_edges(self, person_id: str, spouse_id: str) -> None:
        """Remove every spouse relationship row between these two people
        from the relationship graph (the symmetric canonical pair). Used
        when a re-attribution finds the target already holds the union, so
        the fused identity's stale copy must go without being moved."""
        for u, v in ((person_id, spouse_id), (spouse_id, person_id)):
            if not self.g.has_edge(u, v):
                continue
            for key, data in list(self.g.get_edge_data(u, v).items()):
                if data["rel"].type == "spouse":
                    self.g.remove_edge(u, v, key=key)

    def _drop_child_edge(self, person_id: str, child_id: str) -> None:
        """Remove every parent-child row ``person_id -> child_id`` from
        both the relationship graph and the parent-child-only view. Used by
        the re-attribution when the destination already records the child,
        so the stale fused copy must go without being moved."""
        if self.g.has_edge(person_id, child_id):
            for key, data in list(self.g.get_edge_data(person_id, child_id).items()):
                if data["rel"].type == "parent-child":
                    self.g.remove_edge(person_id, child_id, key=key)
        if self._parent_child_graph.has_edge(person_id, child_id):
            self._parent_child_graph.remove_edge(person_id, child_id)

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
        # The vitals keywords ARE the statement path (M065/S01): Person's
        # constructor translates each inherited value into a SOURCE-LESS
        # statement (empty document_url) and points the winner at it, which
        # is exactly the split's provenance-less copy semantics.  The
        # original keeps every documented claim, so documented provenance is
        # partitioned across the split rather than duplicated onto it.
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
            # M094/S01 T03: the death-origin corroboration signal travels
            # with the death it corroborates (plain field, no statement).
            death_origin_place=(
                original.death_origin_place if inherit_vitals else None
            ),
            # M062/S01: an emigration remark is a stated fact like any other
            # vital; copy it on the same inherit_vitals rule so a split
            # identity does not lose where the document said they went.
            emigration_destination=(
                original.emigration_destination if inherit_vitals else None
            ),
            emigration_year=(
                original.emigration_year if inherit_vitals else None
            ),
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
        # The inherited vitals are the ORIGINAL's extracted facts, so the
        # split identity must carry the statements that cite the documents
        # which stated them -- not only the constructor's provenance-less
        # copies. Without them the export shows the inherited values with no
        # SOUR citation: a fact no reviewer can trace to the extracted
        # text. Appending never moves the winner (it stays on the
        # constructor's copy); the copied claims only add citations, and
        # their stable ids are the originals' own (the claim is the same
        # claim, M065).
        if inherit_vitals:
            for field_name in (
                "sex", "birth_year", "birth_place",
                "death_year", "death_place", "death_context",
                "emigration_destination", "emigration_year",
            ):
                for statement in original.statements_for(field_name):
                    if not statement.document_url:
                        continue
                    new_person._append_statement(
                        field_name, statement.value,
                        document_url=statement.document_url,
                        evidence=statement.evidence,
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
        step so lineage / cycle checks still see the correct ancestry.

        The row statement persisted on the edge travels with it (M068/S02):
        the statement is what the record said about this parent CELL, so
        re-pointing the edge to the surviving duplicate node's id must not
        change or drop it -- that is precisely the drift the guard was
        built to compare against."""
        statement: ParentStatement | None = None
        if self._parent_child_graph.has_edge(old_id, child_id):
            statement = self._parent_child_graph.edges[
                old_id, child_id
            ].get("parent_statement")
        if self.g.has_edge(old_id, child_id):
            for key, data in list(self.g.get_edge_data(old_id, child_id).items()):
                rel = data["rel"]
                if rel.type != "parent-child":
                    continue
                self.g.remove_edge(old_id, child_id, key=key)
                moved = Relationship(
                    type=rel.type, person_a=new_id, person_b=child_id,
                    confidence=rel.confidence, evidence=rel.evidence,
                    parent_statement=rel.parent_statement,
                )
                self.g.add_edge(new_id, child_id, rel=moved, undirected=False)
                if statement is None:
                    statement = rel.parent_statement
        if self._parent_child_graph.has_edge(old_id, child_id):
            self._parent_child_graph.remove_edge(old_id, child_id)
        if statement is None:
            self._parent_child_graph.add_edge(new_id, child_id)
        else:
            self._parent_child_graph.add_edge(
                new_id, child_id, parent_statement=statement,
            )

    def _move_marriage(self, old_id: str, new_id: str, spouse_id: str) -> None:
        """Move the recorded marriage (and its provenance) for the couple
        ``{old_id, spouse_id}`` to ``{new_id, spouse_id}``, so the
        split-off identity's family still exports its MARR data.

        When the destination already carries marriage data for the same
        couple (possible on the M075/S01 re-attribution path, whose target
        is an existing person rather than a fresh identity), the
        destination's own claim wins and the stale source entry is dropped:
        the destination is the identity that survives with the union, so its
        recorded data is the one to keep."""
        old_key = frozenset({old_id, spouse_id})
        new_key = frozenset({new_id, spouse_id})
        if old_key == new_key:
            return
        if old_key in self._marriages:
            old_marriage = self._marriages.pop(old_key)
            if new_key not in self._marriages:
                self._marriages[new_key] = old_marriage
            # M073/S02: the union's person key set moved; the year projection
            # must not keep naming the old endpoint.
            self._marriage_version += 1
        if old_key in self._marriage_provenance:
            old_provenance = self._marriage_provenance.pop(old_key)
            if new_key not in self._marriage_provenance:
                self._marriage_provenance[new_key] = old_provenance

    # ------------------------------------------------------------------
    # Post-crawl row-provenance guards (M063/S02)
    # ------------------------------------------------------------------

    def withhold_surname_harvest(
        self, variant_table: VariantTable | None = None,
    ) -> int:
        """Remove every ``person.surnames`` entry that no row naming the
        person supports, and return the number of entries removed.

        The accumulator (``extraction.self_surname_aliases``, merged in
        ``crawl.process_search_hit``) harvests ``geb. X`` / ``verh. X``
        markers anywhere in a document, including remarks and neighbouring
        families' rows that share a result page. The S01 census's counter 15
        established the legitimate set: a surname is the person's OWN-CELL
        surname when its casefold+umlaut fold matches the person's
        ``primary_surname``, and a SPOUSE surname when its casefold matches a
        recorded spouse's ``primary_surname``. Anything else was harvested
        from the page context, not from a row naming this person.

        Two deliberate narrowings keep this guard from undoing legitimate
        work:

        1. The ``ue`` -> ``u`` fold is the census's own widen
           (:func:`_fold_umlaut_surname`) and the only one applied.
        2. When a variant table is supplied, a surname it explicitly links
           to the person's primary surname is kept too. That link is the
           engine's sanctioned identity route (INV-02), so both spellings of
           one family name stay on the node exactly as
           ``tests/test_crawl_surname_variants.py`` requires; the census
           counts those spellings as harvest because it has no variant
           table, which is a measuring-instrument limitation, not a licence
           to strip them from the graph.

        Removing a surname is display-only: ``person.surnames`` is neither
        the identity key nor part of ``lineage()`` reachability, and
        ``person_stable_id`` reads only ``primary_surname``. No memo depends
        on this set, so nothing needs a version bump. Every person whose set
        shrinks keeps the node and gains an INV-03 note naming the removed
        COUNT only -- never a surname string or a person id.

        Spouse lookup goes through the shared family index
        (:meth:`_indexed_spouses_of`), so the whole pass is O(people + edges)
        -- the index is built once from the final topology, not per person.
        """
        removed_total = 0
        for person in self.people():
            own_surname = _fold_umlaut_surname(person.primary_surname.casefold())
            spouse_surnames = {
                self._people[spouse_id].primary_surname.casefold()
                for spouse_id in self._indexed_spouses_of(person.id)
                if spouse_id in self._people
            }
            canonical_own_surname = (
                person_identity_key(
                    person.primary_given, person.primary_surname, variant_table,
                ).surname
                if variant_table is not None
                else None
            )

            kept: set[str] = set()
            removed = 0
            for surname in person.surnames:
                folded = _fold_umlaut_surname(surname.casefold())
                if folded == own_surname:
                    kept.add(surname)
                    continue
                if surname.casefold() in spouse_surnames:
                    kept.add(surname)
                    continue
                if canonical_own_surname is not None:
                    canonical = person_identity_key(
                        person.primary_given, surname, variant_table,
                    ).surname
                    if canonical == canonical_own_surname:
                        kept.add(surname)
                        continue
                removed += 1

            if removed:
                person.surnames = kept
                self.merge_person_attrs(
                    person.id,
                    notes=[
                        f"Withheld {removed} surname spelling(s) harvested from "
                        "page neighbours: only this person's own-cell surname and "
                        "a recorded marriage partner's surname are kept (row "
                        "provenance guard, INV-03)."
                    ],
                )
                removed_total += removed
        return removed_total

    # ------------------------------------------------------------------
    # Post-crawl family consistency and event linking (M050/S05 T03)
    # ------------------------------------------------------------------

    def reconcile_family_consistency(
        self, variant_table: VariantTable, logger: logging.Logger | None = None,
        *, reattach_death_before_family: bool = True,
        split_concurrent_union_fathers: bool = True,
        merge_cross_document_rows: bool = True,
        rederive_missing_parent_edges: bool = True,
        reattribute_shifted_parent_cells: bool = True,
        residual_same_statement_merge: bool = True,
        day_level_birth_tolerance: bool = True,
        same_content_duplicate_merge: bool = True,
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

        The ordered sub-passes below (5b and 5c were added by M076):

        1. reassign a child's duplicate/wrong-generation father to the
           father whose recorded spouse is the child's resolved mother;
        2. move a dated death event off a child who has children born after
           it onto the parent whose recorded origin the death remark
           matches;
        3. move (or withhold) a stated death that provably is not this
           person's -- a family whose every dated event follows the death by
           more than a generation, or a stated lifespan past the plausible
           maximum -- onto the same-named child who positively owns it, so
           the duplicate merge can then collapse the adult with its hollow
           fragment (M060/S06);
        4. merge duplicate identities for one person when birth data and
           parent pair agree and the duplicate carries no independent facts
           (a hollow death-move remnant, or a restatement with no family);
        5. move a spouse edge onto the same-named identity its source row's
           own stated birth data describes, when the endpoint it was
           resolved onto now contradicts that data and exactly one identity
           positively agrees (zero or several agreeing identities withhold
           the edge with an INV-03 note);
        5b. re-derive a dropped parent edge from the same-stable_id sibling
           node (M076/S01): when two nodes share one content stable id
           (same name, birth and death) AND a recorded spouse, one carries
           two recorded parent cells and the other carries exactly one of
           them, the empty father-or-mother cell is a dropped edge rather
           than a parent disagreement -- INV-02's different-parent split
           requires both sides to STATE a parent and differ, so a cell the
           partial node never states is missing data, not evidence of a
           second family. The empty cell's edge (its evidence and row
           statement) is copied from the fuller node BEFORE the duplicate
           merge runs, so the pair becomes parent-set-equal and the ordinary
           merge can collapse it. Strict guards: same stable id, a shared
           recorded spouse, a non-empty partial parent set, a strict
           name-key subset, no direct edge between the pair, and exactly the
           stated missing cells -- a node with no parent data, a differently
           stated parent, or the 8 different-parent clusters gain nothing. A
           re-run cannot re-add an edge: after the copy the sets are equal.
           CONDITIONAL (``rederive_missing_parent_edges``): skipped entirely
           when the field rollback is off;
        5c. re-attribute a SHIFTED parent cell to its correct cell (M076/S02):
           a cell's role is the sex its labelled column states (D-14), and
           sex is a statement-backed field, so a name recorded in the wrong
           cell leaves its node holding both sexes while only the merge
           winner -- whichever document arrived first -- decides the exported
           HUSB/WIFE slot. When exactly one stated value is corroborated by a
           document that also places a co-parent of the SAME child in the
           complementary cell (a complete, self-consistent couple) and the
           other has no such companion, the winner moves to the corroborated
           value: the name is re-attributed to the correct cell without
           adding, removing or re-pointing an edge. Symmetric for
           mother-in-father-cell and father-in-mother-cell; both sides
           corroborated, neither corroborated, a parent with one stated cell,
           a child with fewer than two recorded parents and a value that
           already wins are all left untouched, so a genuinely different
           parent name (the different-parent bucket, INV-02) never moves.
           Its terminal step, ``_withhold_same_sex_parent_edges`` (run after
           every pass that moves a parent edge), withholds the later parent
           edge of a pair that is STILL same-sex after the repair -- that
           pair is a real conflict rather than a shifted cell, and exporting
           it would render a same-sex HUSB/WIFE couple. INV-03 shape: edge
           rejected, both people kept, note on both.
           CONDITIONAL (``reattribute_shifted_parent_cells``): skipped
           entirely when the field rollback is off;
           its terminal grandmother gate, ``_withhold_grandmother_mother_edges``
           (always run, M081/S01), withholds a child's stated-mother edge when
           that "mother" is the father's OWN recorded mother -- the
           document-order-independent form of the crawl-time register gate,
           which only fires when the father's parents arrived first.
           INV-03 shape: edge rejected, both people kept, note on both;
        6. re-run the duplicate merge when sub-pass 5 removed an edge or
           sub-pass 5b added a parent edge (M060/S04, M076/S01): a duplicate
           whose only family structure was the borrowed union is hollow only
           AFTER that move, so the sub-pass 4 refusal was correct when it
           ran and is stale by now. The same conservative predicate decides
           again -- no tolerance is relaxed, no similarity measure is added
           -- and a duplicate that still carries its own family is still
           refused;
        7. merge two differently-named identities that are two
           transcriptions of ONE family-sheet row (M057/S02): identical
           fully-dated birth (year, month AND day), identical recorded
           parent set, at least two other shared children, compatible
           place/death/sex data, no direct edge -- and no single document
           asserting both (the twin guard: the two identities' parent-child
           edge documents must be disjoint). The given names differ, so the
           name key can never fold them; the evidence is purely structural.
           CONDITIONAL (``merge_cross_document_rows``): skipped entirely when
           the field rollback is off;
        8. split one father's two concurrent recorded unions onto two
           same-named identities (M061/S02): when both unions hold at least
           two dated children and their childbearing windows overlap beyond
           a single shared year (or interleave), the older union stays with
           the original father and the other union's spouse edge, marriage
           and children move to a fresh distinct same-named father. Adjacent
           windows -- an ordinary remarriage -- refuse, and a child whose
           second parent cell is unrecorded is never a union;
        9. move a family off a death-correct same-named identity onto the
           adult the source records for it (M060/S06), withholding the
           family when more than one same-named identity could own it and
           minting a distinct dateless adult when none exists;
        10. link a same-named child's separate birth and death records when
           the death falls after the birth inside a plausible child
           lifespan;
        11. withhold parent-child edges whose parent death now precedes the
           child's birth, or whose child's birth predates the parent's other
           recorded children by more than a plausible maximum (INV-03: edge
           rejected, both people kept);
        11a. withhold a stated BIRTH that its own dated children prove false
           (M097/S05): the birth is stated once, every dated child's birth
           year is strictly earlier, and those children's winning birth
           statements cite at least two independent documents -- the FACT is
           rejected, so the correct child edges survive (INV-03) instead of
           being withheld on the impossible birth;
        12. note each same-name pair the duplicate merge (sub-pass 4) leaves
           split because one side states a vital datum the other lacks -- an
           INV-03 note on both nodes naming the field labels only, plus one
           DEBUG ledger line with action/reason and ids -- and
        13. emit one DEBUG ledger line per correction -- person ids, reason
           code and stated years only, never a name or document text.

        Returns the recorded changes in application order. Safe to call more
        than once: every sub-pass is keyed on a still-present inconsistency,
        so a second call finds nothing left to do.

        ``reattach_death_before_family`` is sub-pass 9's field rollback
        (``config.CrawlConfig`` / ``--no-death-before-family-reattach``):
        with it False the reattachment sub-pass is skipped entirely and the
        pre-M060/S06 shape is restored exactly -- the impossible child edges
        are still withheld by sub-pass 11 with their note, they are simply
        never moved, and the same-named adult fragment stays split.

        ``split_concurrent_union_fathers`` is sub-pass 8's field rollback
        (``config.CrawlConfig`` / ``--no-concurrent-union-father-split``):
        with it False no father is split and no identity minted, so the fused
        father keeps both unions exactly as the crawl resolved them. Every
        other sub-pass still runs, and none of them moves or empties a union
        on its own -- a child's parent pair is only moved by this sub-pass.

        ``merge_cross_document_rows`` is sub-pass 7's field rollback
        (``config.CrawlConfig`` / ``--no-cross-document-row-merge``): with it
        False the cross-document row merge is skipped entirely and both
        transcriptions stay as separate nodes, exactly as the crawl resolved
        them. Every other sub-pass still runs; a pair that already merged as
        an ordinary same-name duplicate is unaffected (that is sub-pass 4's
        predicate, not this one).

        ``rederive_missing_parent_edges`` is sub-pass 5b's field rollback
        (``config.CrawlConfig`` / ``--no-parent-edge-rederivation``): with it
        False the missing-parent re-derivation is skipped entirely, so the
        partial node keeps its empty cell and the pair stays split exactly as
        the crawl resolved it. Every other sub-pass still runs.

        ``reattribute_shifted_parent_cells`` is sub-pass 5c's field rollback
        (``config.CrawlConfig`` / ``--no-parent-cell-reattribution``): with it
        False the shifted-cell re-attribution is skipped entirely, so each
        parent keeps whichever cell role the crawl recorded first -- the
        pre-M076/S02 export slotting exactly. Its terminal same-sex withhold
        is skipped with it, because the pre-M076/S02 behaviour the rollback
        restores is the same-sex pair reaching the export under
        ``families()``' tie-break with its "both recorded same sex" review
        note. Every other sub-pass still runs.

        ``residual_same_statement_merge`` is the M068/S03 relaxation of
        sub-pass 4's duplicate predicate (``config.CrawlConfig`` /
        ``--no-residual-same-statement-merge``): with it False two same-named
        children whose recorded parent STATEMENTS agree but whose parent NODE
        ids differ are refused as "different parents" exactly as pre-S03.
        With it True (the default) the pair is one person restated, so the
        node-id difference no longer blocks the merge. The concurrent-union
        and fused-spouse marker guards are unconditional -- no flag relaxes
        them.

        ``day_level_birth_tolerance`` is the M068/S03 relaxation of the
        duplicate predicate's birth DATE comparison
        (``config.CrawlConfig`` / ``--no-day-level-birth-tolerance``): with it
        True a same-year day/month difference is tolerated, because two sheets
        transcribing one birth commonly disagree by a few days while naming
        the same year. With it False the pre-S03 year+month+day comparison is
        restored exactly. The tolerance never widens YEARS (a different-year
        pair is still refused), the place comparison is untouched, and the
        redundancy/anchor checks still decide -- two data-bearing identities
        born the same year but holding their own families stay split for a
        human rather than being merged by the tolerance alone.
        """
        log = logger or logging.getLogger(__name__)
        changes: list[FamilyConsistencyChange] = []

        self._reconcile_children_with_mothers(changes, log)
        self._reassign_impossible_death_events(variant_table, changes, log)
        self._relocate_impossible_family_death(variant_table, changes, log)
        self._merge_duplicate_identities(
            variant_table, changes, log,
            residual_same_statement_merge=residual_same_statement_merge,
            day_level_birth_tolerance=day_level_birth_tolerance,
            same_content_duplicate_merge=same_content_duplicate_merge,
        )
        before_spouse_repair = len(changes)
        self._reassign_mismatched_spouse_edges(variant_table, changes, log)
        if rederive_missing_parent_edges:
            # Sub-pass 5b runs after the spouse repair so a re-attributed
            # spouse edge is the one the shared-spouse gate reads, and before
            # the merge re-run so the re-derived pair collapses in this call.
            self._rederive_missing_parent_edges(variant_table, changes, log)
        if len(changes) != before_spouse_repair:
            # The spouse repair can hollow a duplicate after sub-pass 4
            # decided it was redundant, and the re-derivation can make a
            # parent-set-differing pair mergeable; no other sub-pass changes
            # that decision, so the re-run is gated on either having acted.
            self._merge_duplicate_identities(
                variant_table, changes, log,
                residual_same_statement_merge=residual_same_statement_merge,
                day_level_birth_tolerance=day_level_birth_tolerance,
                same_content_duplicate_merge=same_content_duplicate_merge,
            )
        if reattribute_shifted_parent_cells:
            # Sub-pass 5c runs after 5b and the merge re-run so every parent
            # cell it compares is final: 5b may have completed the pair the
            # corroboration gate needs, and the merge may have collapsed the
            # two nodes of the shifted child into the one that now holds the
            # full pair.
            self._reattribute_shifted_parent_cells(changes, log)
        if merge_cross_document_rows:
            self._merge_cross_document_same_rows(
                variant_table, changes, log,
            )
        if split_concurrent_union_fathers:
            self._split_concurrent_union_fathers(variant_table, changes, log)
        if reattach_death_before_family:
            self._reattach_death_before_family_edges(variant_table, changes, log)
        self._link_child_birth_death_records(variant_table, changes, log)
        # Fix 2/A': fill any still-unsexed parent from its recorded cell
        # label, after the shift repair (5c) and before the same-sex guard so
        # the guard can judge the pair instead of leaving two unsexed
        # co-parents in an arbitrary HUSB/WIFE slot. Consumes the crawl's
        # parent-cell sex claims.
        self._apply_parent_cell_sexes(changes, log)
        if reattribute_shifted_parent_cells:
            # 5c's terminal step: a same-sex parent pair that survived the
            # shifted-cell repair is a real conflict, so its later edge is
            # withheld here. Deliberately after every pass that moves a
            # parent edge (8/9) and gated by 5c's own rollback, because the
            # pre-M076/S02 behaviour the rollback restores is exactly the
            # same-sex FAM export slotting with its review note.
            self._withhold_same_sex_parent_edges(changes, log)
        # M081/S03: a lone death that the person's own dated children prove
        # false is the wrong side of the contradiction. Withhold the death
        # fact and keep the child edges, BEFORE the chronological pass rejects
        # those edges on the very death that cannot be right. Runs after every
        # duplicate merge so the children (and their birth documents) are the
        # consolidated identities, and reads the final graph so the decision
        # does not depend on document or edge order.
        self._retract_same_date_death_as_marriage(changes, log)
        self._retract_death_contradicted_by_family(changes, log)
        # M097/S05: the same contradiction on the BIRTH side. A stated birth
        # that follows every dated child's birth makes every child edge
        # impossible, so withhold the fact BEFORE the chronological pass
        # rejects those (correct) edges on it, and before the deferred-claim
        # restore judges a claim the crawl refused on that same birth.
        self._retract_birth_contradicted_by_children(changes, log)
        # M081/S03 terminal half of the same repair: a parent-child claim the
        # crawl refused only on the (now retracted or contested) death is
        # restored before the chronological pass, whose birth/death
        # arithmetic then never rejects it.
        self._restore_deferred_parent_child_claims(changes, log)
        # M081/S01: document-order-independent grandmother gate. Deliberately
        # after every duplicate merge (so the father's recorded parents are
        # consolidated) and before the chronological withhold, which then
        # never sees the wrong edge at all. Always-run: this is a stated
        # structural contradiction, not a field-toggle repair.
        self._withhold_grandmother_mother_edges(variant_table, changes, log)
        self._withhold_impossible_parent_child_edges(changes, log)
        if same_content_duplicate_merge:
            # M077: the withhold passes above can leave an identity hollow
            # (its recorded family was moved or withheld after the last merge
            # run), which is exactly the shape the same-content evidence
            # collapses. Run the merge once more over the final topology; the
            # predicate is idempotent, so an unchanged graph costs one group
            # walk and merges nothing.
            self._merge_duplicate_identities(
                variant_table, changes, log,
                residual_same_statement_merge=residual_same_statement_merge,
                day_level_birth_tolerance=day_level_birth_tolerance,
                same_content_duplicate_merge=same_content_duplicate_merge,
            )
        # Last, so the notes describe the surviving identities rather than a
        # pair a later sub-pass went on to merge or move.
        self._note_withheld_duplicate_restatements(variant_table, log)
        # The terminal plausibility withholds, deliberately AFTER the final
        # merge: the duplicate merge (and its same-content re-run) can fuse
        # two same-named nodes and recreate any of these impossible shapes
        # -- a death-only fragment onto a birth-dated identity, a spouse
        # edge between two people of one recorded sex, a marriage predating
        # a spouse's birth, a parent-child pair sharing one content id.
        # Every one of them is idempotent, so the early withhold (where one
        # exists) and this re-check never double-record a change.
        self._withhold_self_as_parent_child_edges(changes, log)
        self._withhold_same_sex_spouse_edges(changes, log)
        self._withhold_impossible_marriages(changes, log)
        self._withhold_death_before_birth_deaths(changes, log)
        # M097/S05 terminal re-check of the birth-side contradiction: the
        # same duplicate merge can move a garbage birth onto an identity that
        # now holds dated children, and it must be withheld BEFORE the
        # chronological re-check below rejects those edges on it. Idempotent.
        self._retract_birth_contradicted_by_children(changes, log)
        # The chronological parent-child re-check also belongs in the
        # terminal cluster: the final duplicate merge can move a
        # birth-dated adult's edges onto a same-named infant identity (or
        # fuse the child side), recreating a birth-year gap the mid-sequence
        # run of the pass already judged. The pass is idempotent, so this
        # call only ever withholds edges the merge created after its first
        # run.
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
                # M094 review (item 2): a single "mother" who is actually
                # the recorded father's OWN mother is the register's
                # grandmother-as-mother shape -- she is not this child's
                # mother, so the father edge is already correct and must not
                # be re-pointed onto her spouse (the grandfather). The
                # grandmother gate withholds that mother edge later; skipping
                # the re-point here stops this pass from manufacturing a
                # grandfather edge in the window before it runs.
                if mother_id in self.parents_of(fathers[0]):
                    continue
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
        moved.

        The persisted row statement travels with each edge (M068/S02): it
        describes the record's parent CELL, so a re-point onto another
        duplicate parent node must leave it untouched."""
        moved = False
        statement: ParentStatement | None = None
        for key, data in list(self.g.get_edge_data(old_id, child_id, default={}).items()):
            rel = data["rel"]
            if rel.type != "parent-child":
                continue
            self.g.remove_edge(old_id, child_id, key=key)
            # add_relationship bumps the topology counter too, but it may
            # return early on a duplicate-evidence edge, and the removal
            # above already changed topology (D085) -- so the family /
            # lineage indexes must be invalidated here, or a re-point that
            # collapsed onto already-recorded evidence would leave
            # ``parents_of`` naming the old parent.
            self._topology_version += 1
            self.add_relationship(Relationship(
                type=rel.type, person_a=new_id, person_b=child_id,
                confidence=rel.confidence, evidence=rel.evidence,
                parent_statement=rel.parent_statement,
            ))
            if rel.parent_statement is not None:
                statement = rel.parent_statement
            moved = True
        still_a_parent = any(
            data["rel"].type == "parent-child"
            for data in self.g.get_edge_data(old_id, child_id, default={}).values()
        )
        if moved and not still_a_parent and self._parent_child_graph.has_edge(old_id, child_id):
            self._parent_child_graph.remove_edge(old_id, child_id)
        if moved:
            # add_relationship persists the statement unless it returned
            # early on a duplicate-evidence edge; re-state it explicitly so
            # the recorded side is never left bare (which the guard would
            # read as "incomplete").
            if statement is None and self._parent_child_graph.has_edge(new_id, child_id):
                statement = self._parent_child_graph.edges[
                    new_id, child_id
                ].get("parent_statement")
            if statement is None:
                if not self._parent_child_graph.has_edge(new_id, child_id):
                    self._parent_child_graph.add_edge(new_id, child_id)
            else:
                self._parent_child_graph.add_edge(
                    new_id, child_id, parent_statement=statement,
                )
        return moved

    def _same_name_parent_candidates(
        self,
        person_id: str,
        variant_table: VariantTable,
        logger: logging.Logger | None = None,
    ) -> set[str]:
        """Parent ids recorded for this person or for a same-named identity
        whose birth data positively agrees with theirs.

        A duplicate under the same name can hold the parent edges the
        survivor is about to inherit (the father sheet's child row minted a
        separate identity while the son's own record carried the family).
        Reading those parent ids lets the death move see the father before
        the duplicate merge runs, without ever consulting a same-named
        identity whose birth data says it is a different generation.

        The two identities must POSITIVELY AGREE on at least one stated birth
        datum -- the same extracted year, or ``normalize_place``-equal birth
        places. Missing data is not agreement: an absent birth year or place
        on either side says nothing about whether the two are one person, and
        treating that silence as a match let an adult's death event be matched
        against the father of an unrelated same-named child (the 1861
        Friedenstal death that landed on a b.1882 Johann). The person's own
        recorded parents are always included, unconditionally.

        ``logger`` is optional: when given, every withheld borrow writes one
        name-free DEBUG ledger line (the two person ids plus the reason code)
        so an operator can see that a same-named identity's family structure
        was refused -- never a name, place or document text."""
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
            if not self._birth_data_positively_agrees(person_id, other_id):
                if logger is not None:
                    # One name-free ledger line in the pass's own format: ids
                    # plus the subject's stated birth year (the datum the
                    # agreement test failed to find echoed on the other
                    # side), so a refusal is diagnosable without a name,
                    # place or document text.
                    logger.debug(
                        "[family-consistency] action=withhold-parent-borrow "
                        "reason=no-shared-birth-datum person=%s related=%s "
                        "birth=%s death=-",
                        person_id,
                        other_id,
                        _extract_year(person.birth_year) or "-",
                    )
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
        recorded origin (``Poland``) matching the death's ORIGIN is the
        positive statement that the death belongs to that generation. When
        exactly one parent fits and that parent has no conflicting death of
        its own, the death data and its provenance move; otherwise the death
        is left where it is, on its own (already distinct) death-event
        identity.

        M094/S01 T03: the comparison consults the death's stated origin
        (``Person.death_origin_place``, recorded by the crawl's death-row
        guard from the register's ``Birthplace``/``Born`` column) when one
        was stated, falling back to ``death_place`` when it was not. The
        columnar death register states the EVENT place (``Neu Arcis``) and
        the deceased's ORIGIN (``Poland``) separately, so comparing the
        event place against the parent's birth place -- the pre-T03 rule --
        could never fire on the real corpus. The fallback keeps the
        original synthetic contract (a register without that column, whose
        event place doubles as the only stated origin, still moves).
        """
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
            # T03: the death's own stated origin is the positive signal;
            # a register without the origin column states only the event
            # place, which then stands in for it (pre-T03 behaviour).
            death_origin = person.death_origin_place or person.death_place
            if not death_origin:
                continue
            candidates: list[str] = []
            for parent_id in self._same_name_parent_candidates(
                person_id, variant_table, logger,
            ):
                parent = self._people[parent_id]
                if parent.sex == "F":
                    continue
                if not parent.birth_place:
                    continue
                if normalize_place(parent.birth_place) != normalize_place(death_origin):
                    continue
                parent_death = parse_date(parent.death_year)
                if parent_death is not None and parent_death.year != death.year:
                    continue
                candidates.append(parent_id)
            if len(candidates) != 1:
                continue
            target_id = candidates[0]
            self._transfer_death_facts(person_id, target_id)
            self._record_consistency_change(
                changes, logger,
                action="reassign-death",
                reason="parent-origin-matches-death-remark",
                person_id=person_id,
                related_ids=(target_id,),
                birth_year=person.birth_year,
                death_year=str(death.year),
            )

    @staticmethod
    def _move_field_statements(
        source: "Person", target: "Person", field_name: str,
    ) -> None:
        """Move every recorded claim for one statement-backed field from
        ``source`` to ``target`` (M065/S01, D195).

        The claims keep their document and evidence -- the death's citing
        documents travel with the fact -- and the target adopts the
        source's winner only when the target states no value of its own.
        The source then FORGETS the field's statements, not merely its
        pointer: the caller established the death is not the source's, so a
        later derived read must not resurrect it.
        """
        source_winner = source.winner_statement(field_name)
        adopt_winner = target.winner.get(field_name) is None
        for statement in source.statements_for(field_name):
            target._append_statement(
                statement.field,
                statement.value,
                document_url=statement.document_url,
                evidence=statement.evidence,
            )
        source._forget_statements(field_name)
        if adopt_winner and source_winner is not None:
            adopted = target.statements.get(
                (
                    source_winner.field,
                    source_winner.value,
                    source_winner.document_url,
                )
            )
            if adopted is not None:
                target._set_winner(field_name, adopted.statement_id)

    def _transfer_death_facts(self, source_id: str, target_id: str) -> list[str]:
        """Move a stated death (year, place, context, kind) and its stated
        origin and everything that cites it from one identity to another,
        returning the field names moved.

        A value already stated on the target is never overwritten (the
        target's own statement wins); the source's field is cleared either
        way, because the caller has established the death is not the
        source's. Provenance, the death-year citation tally and the
        ``Sources disagree on death`` notes travel with the fact so a later
        plurality decision still compares against the sources that stated
        it. Both callers (the parent-origin death move and the
        death-after-family relocation) mean the same thing by "the death
        belongs to that person", so this is one implementation, not two."""
        source = self._people[source_id]
        target = self._people[target_id]
        moved_fields = [
            field
            for field in (
                "death_year", "death_place", "death_context", "death_kind",
                # M094/S01 T03: the death's stated origin is provenance for
                # these facts and must travel with them, so a later
                # order-independent pass compares the DEATH'S origin, not
                # the event place.
                "death_origin_place",
            )
            if getattr(source, field) is not None
        ]
        for field in moved_fields:
            if field in STATEMENT_FIELDS:
                # A statement-backed death field travels as its recorded
                # claims (M065/S01, D195): every document that stated the
                # death now cites the person the death belongs to, and the
                # target adopts the winner only when it states no value of
                # its own -- a stated target value is never overwritten.
                self._move_field_statements(source, target, field)
            else:
                # death_kind is a plain field beside the derived
                # death_context; it copies first-set like before.
                if getattr(target, field) is None:
                    setattr(target, field, getattr(source, field))
                setattr(source, field, None)
        for field in moved_fields:
            provenance = source.fact_provenance.pop(field, None)
            if provenance is not None and field not in target.fact_provenance:
                target.fact_provenance[field] = provenance
        # Carry the death-year citation tally with the fact, so a later
        # plurality decision compares against the sources that stated it.
        source_tallies = self._date_tallies.get(source_id, {}).pop("death_year", None)
        if source_tallies:
            target_tallies = (
                self._date_tallies.setdefault(target_id, {})
                .setdefault("death_year", {})
            )
            for value, urls in source_tallies.items():
                target_tallies.setdefault(value, set()).update(urls)
        # Move death-disagreement notes with the fact they describe.
        remaining = []
        for note in source.notes:
            if note.startswith("Sources disagree on death"):
                if note not in target.notes:
                    target.notes.append(note)
            else:
                remaining.append(note)
        source.notes = remaining
        return moved_fields

    def _withhold_death_facts(self, person_id: str) -> str | None:
        """Remove a death the person provably cannot have, keeping the person
        (INV-03's shape: the check rejects the fact, never the person).

        Returns the stated death year as the ledger/note value, or ``None``
        when there was nothing to remove. Provenance and the death-year tally
        go with the fact: a value no longer on the Person must not keep a
        citation that would make the review index show a fact the export does
        not carry. The removed year is reported back so the caller's note and
        ledger line can name it (years only, never a name)."""
        person = self._people[person_id]
        death = parse_date(person.death_year)
        if death is None:
            return None
        # Remove the withheld claims rather than demoting their winner
        # (M065/S01, D195): the graph proved this death is not the person's,
        # so a later derived read must not resurrect it from a lower-priority
        # statement.  death_kind is the plain field beside death_context.
        for field in ("death_year", "death_place", "death_context"):
            person._forget_statements(field)
            person.fact_provenance.pop(field, None)
        person.death_kind = None
        person.fact_provenance.pop("death_kind", None)
        # M094/S01 T03: the withheld death's origin was corroboration for a
        # fact that is no longer here, so it goes with it.
        person.death_origin_place = None
        self._date_tallies.pop(person_id, None)
        # A death-disagreement note describes a fact that is no longer here.
        person.notes = [
            note for note in person.notes
            if not note.startswith("Sources disagree on death")
        ]
        return str(death.year)

    def _withhold_birth_facts(self, person_id: str) -> str | None:
        """Remove a birth the person provably cannot have, keeping the person
        (INV-03's shape: the check rejects the fact, never the person).

        Returns the stated birth year as the ledger/note value, or ``None``
        when there was nothing to remove. Provenance and the birth-year tally
        go with the fact: a value no longer on the Person must not keep a
        citation that would make the review index show a fact the export does
        not carry. The place goes with it, exactly as the death withholder
        keeps a death's place beside its year -- both cells are one statement
        of one event. A birth-disagreement note describes a fact that is no
        longer here, so it goes too."""
        person = self._people[person_id]
        birth = parse_date(person.birth_year)
        if birth is None:
            return None
        for field in ("birth_year", "birth_place"):
            person._forget_statements(field)
            person.fact_provenance.pop(field, None)
        tallies = self._date_tallies.get(person_id)
        if tallies is not None:
            tallies.pop("birth_year", None)
            if not tallies:
                self._date_tallies.pop(person_id, None)
        person.notes = [
            note for note in person.notes
            if not note.startswith("Sources disagree on birth")
        ]
        return str(birth.year)

    def _withhold_death_before_birth(
        self, person_id: str,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> bool:
        """Withhold a stated death whose year precedes the person's stated
        birth year (INV-03 shape: the fact is rejected, the person is kept).

        The identity-resolution policy deliberately keeps the impossible
        pair note-only (M047/S03, M070/S02), so it reaches the finished
        graph; the death-relocation sub-pass calls this early so the later
        sub-passes never reason from the impossible death, and the terminal
        sweep calls it again after every merge (the duplicate merge can fuse
        a death-only fragment back onto a birth-dated identity). No owner is
        ever guessed (INV-02): a death before this person's birth belongs to
        someone born earlier, and no recorded statement positively
        identifies them. Returns True when a death was withheld.
        """
        person = self._people.get(person_id)
        if person is None:
            return False
        # M097/S05/T03 (R192): the death must not be rejected on a birth that
        # is ITSELF the impossible fact. When the person's own dated children
        # prove the stated birth false (two independent documents, the T02
        # doctrine), the birth is the side to withhold -- suppressing the
        # death here would also cost an otherwise-supported death fact. The
        # birth retraction pass runs later in the same reconcile and rejects
        # the birth; this guard keeps the death until then.
        if (
            self.impossible_fact_withholding
            and self._birth_after_children_contradiction(person_id)
        ):
            return False
        # Two resolutions of one impossibility (M097/S05): the year-level
        # signal the identity split uses (kept for the parse shapes only
        # it accepts, e.g. a year range), OR -- with the S05 field rollback
        # on -- the full-date comparison that catches the same-year shape
        # (birth 14 Dec 1907, death 2 Jan 1907) the year-only signal cannot
        # see. Either one proves the death is not this person's.
        if not (
            _death_precedes_birth(person.death_year, person.birth_year)
            or (
                self.impossible_fact_withholding
                and death_date_precedes_birth_date(
                    person.birth_year, person.death_year,
                )
            )
        ):
            return False
        withdrawn_year = self._withhold_death_facts(person_id)
        if withdrawn_year is None:  # defensive: the parse succeeded above
            return False
        note = (
            "Family consistency pass withheld this person's stated "
            f"death ({withdrawn_year}): the stated death precedes "
            "the person's stated birth, so the death cannot be "
            "this person's, and no same-named identity could be "
            "positively identified as its owner -- verify against the "
            "source documents."
        )
        if note not in person.notes:
            person.notes.append(note)
        self._record_consistency_change(
            changes, logger,
            action="withhold-death",
            reason="death-before-birth",
            person_id=person_id,
            death_year=str(withdrawn_year),
        )
        return True

    def _withhold_death_before_birth_deaths(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """The terminal re-check of the death-before-birth withhold, run
        after every merge in the reconcile pass (the duplicate merge and its
        final re-run can fuse a death-only same-named fragment onto a
        birth-dated identity, recreating the impossible pair the early
        sub-pass already withheld once). Idempotent: the survivor holds no
        death-before-birth pair, so a second call finds nothing."""
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if person_id not in self._people:
                continue
            self._withhold_death_before_birth(person_id, changes, logger)

    def _withheld_child_event_predates_death(
        self, person_id: str, death_year: int, birth_year: int | None,
    ) -> bool:
        """Does a WITHHELD parent-child edge state a family event that
        breaks the "the whole family follows this death" premise?

        A withheld edge is gone from the recorded family, so the death-
        before-family pass would otherwise read the remaining events as the
        complete family and withhold an otherwise-supported death (M097/S05/
        R192: a withheld edge must not suppress a death fact). The child's
        current stated birth year is the same positive statement a recorded
        edge carries -- it is read at decision time, so a birth arriving
        after the withhold still counts. An impossible child year (before the
        parent's own plausible childbearing floor) is not evidence, matching
        ``_plausible_family_event_years``; a missing year is silence. Only
        calls made while the S05 field rollback is on, because with it off
        the pre-M097 death withhold is the contract.
        """
        for parent_id, child_id in self._withheld_parent_child_pairs:
            if parent_id != person_id:
                continue
            child = self._people.get(child_id)
            if child is None:
                continue
            year = _extract_year(child.birth_year)
            if year is None:
                continue
            if (
                birth_year is not None
                and year < birth_year + MIN_PARENT_CHILD_GAP_YEARS
            ):
                continue
            if year <= death_year + CONFLICTING_YEAR_GAP_THRESHOLD:
                return True
        return False

    def _relocate_impossible_family_death(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Move (or withhold) a stated death that provably is not this
        person's, when the person is the one holding the family (M060/S06).

        ``_reattach_death_before_family_edges`` handles the opposite shape:
        a child-death-correct person holding an adult family, where the
        FAMILY is someone else's. This pass handles the two shapes where the
        DEATH is the borrowed fact:

        1. **death after family.** The person is recorded in a dated
           MARRIAGE more than ``CONFLICTING_YEAR_GAP_THRESHOLD`` years after
           the death, and every dated family event (each spouse's recorded
           marriage year, each child's stated birth year) falls after it too.
           One generation is the documented threshold for "these two years
           cannot belong to one person", so a marriage that starts that long
           after a death cannot be the dead person's -- the family is the
           surviving evidence of an adult's life and the death belongs to
           someone else. The dated marriage is required because it is the
           event that names this person as a participant (a bare child edge
           can be a name-only father cell borrowed from another register);
           without it the pass cannot tell which side of the contradiction is
           wrong and does nothing. A handful of years past a death is date
           noise (posthumous birth, a mistyped year) and is left to the
           chronological withhold pass, which is why the threshold is a
           generation and not the one-year posthumous allowance.
        2. **death beyond a plausible lifespan.** The stated death is more
           than ``MAX_LIFESPAN_YEARS`` after the person's own stated birth,
           so the pair cannot be one life.

        The shape T02 owns is excluded explicitly: a person who died before
        reaching ``MIN_MARRIAGE_AGE_YEARS`` held a family that is someone
        else's, and that pass moves the family -- moving the death here would
        leave the impossible family in place. A family whose own span exceeds
        a plausible lifespan is likewise left alone: more than one of its
        facts is broken, and this pass must not choose which.

        Where the death goes. For the death-after-family shape the owner is a
        positively stated same-named child: an identity that states a birth
        within ``MAX_CHILD_EVENT_LINK_YEARS`` of the death year (so the death
        year is a plausible age at death for that child), states no death of
        its own, and holds no family. Exactly one such identity is the owner
        and the death facts move there -- the measured Ludwig shape, where a
        same-named infant's 1837 death sat on the adult whose marriage and
        children start in the 1850s. Two or more candidates is a guess between
        real people and nothing moves. For the lifespan shape there is no
        positive statement about which same-named person owns the death, so
        none is ever guessed.

        When no owner can be identified the death is WITHHELD from the person
        with a reviewable note naming the stated year: leaving an impossible
        death on the person is the defect, and INV-02 forbids guessing an
        owner. Removing it also lets the duplicate merge (which runs next)
        collapse the adult with its hollow same-named fragment -- the
        ``_family_postdates_stated_death`` guard refuses that merge while the
        impossible death is still there.

        Idempotent: a moved death is no longer on the source, a withheld one
        is gone, and neither receiver becomes a candidate (the owner holds no
        family; the withheld person holds no death).

        M097/S05/T03 (R192): a WITHHELD parent-child edge is absence of
        evidence, never evidence that the family ends before the death. When
        the person holds one whose child is dated on or before the generation
        threshold, the family is not provably all-after-the-death, so the
        borrowed-death decision is declined and the otherwise-supported death
        stays (``_withheld_child_event_predates_death``). The guard is part of
        the S05 field rollback."""
        group_of: dict[str, tuple[str, str]] = {}
        groups = self._identity_key_groups(variant_table)
        for key, ids in groups.items():
            for pid in ids:
                group_of[pid] = key

        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if person_id not in self._people:
                continue
            person = self._people[person_id]
            death = parse_date(person.death_year)
            if death is None:
                continue
            # A stated death year BEFORE the person's stated birth year is
            # impossible for one life -- the strongest form of the borrowed
            # death, and the one the identity resolution deliberately keeps
            # note-only (M047/S03, M070/S02: when the death row's birth data
            # agrees with the default, the impossibility stays a
            # disagreement note instead of a split). Withheld here (INV-03
            # shape: the fact is rejected, the person is kept) so the later
            # sub-passes never reason from the impossible death. The shared
            # helper also runs as the terminal sweep, because the duplicate
            # merge can fuse a death-only fragment back onto a birth-dated
            # identity after this pass has run.
            if self._withhold_death_before_birth(person_id, changes, logger):
                continue
            birth_year = _extract_year(person.birth_year)
            event_years = self._dated_family_event_years(person_id)
            lifespan_impossible = (
                birth_year is not None
                and death.year - birth_year > MAX_LIFESPAN_YEARS
            )
            earliest_event = min(event_years) if event_years else None
            married_after = self._dated_marriage_years(person_id)
            family_after_death = (
                earliest_event is not None
                and earliest_event > death.year + CONFLICTING_YEAR_GAP_THRESHOLD
                # A dated MARRIAGE is the positive statement that the person
                # themselves lived past the death as an adult: a marriage row
                # names the spouse, while a bare child edge can be a
                # name-only father cell misattributed from another person's
                # register. Without it the graph cannot tell which side of the
                # contradiction is borrowed (a real death event beside a
                # borrowed child, or a borrowed death beside a real family),
                # so nothing is moved or withheld.
                and any(
                    year > death.year + CONFLICTING_YEAR_GAP_THRESHOLD
                    for year in married_after
                )
                # M097/S05/T03 (R192): a WITHHELD parent-child edge is not
                # the absence of a family event. If its child is dated on or
                # before the generation threshold, the family is not wholly
                # after the death and the death must stay -- otherwise the
                # withhold would suppress an otherwise-supported fact.
                and not (
                    self.impossible_fact_withholding
                    and self._withheld_child_event_predates_death(
                        person_id, death.year, birth_year,
                    )
                )
            )
            if not lifespan_impossible and not family_after_death:
                continue
            if family_after_death:
                if (
                    birth_year is not None
                    and death.year - birth_year < MIN_MARRIAGE_AGE_YEARS
                ):
                    # T02's shape: a child's death with an adult family on it.
                    # The family moves; the death stays where it belongs.
                    continue
                if (
                    birth_year is not None
                    and max(event_years) - birth_year > MAX_LIFESPAN_YEARS
                ):
                    # The family's own span is impossible, so more than one
                    # fact is broken. Leave the whole shape for a human.
                    continue
            key = group_of.get(person_id)
            owner_id: str | None = None
            ambiguous_owners: list[str] = []
            if family_after_death and key is not None:
                owners = [
                    other_id
                    for other_id in groups.get(key, [])
                    if other_id != person_id
                    and other_id in self._people
                    and self._death_owner_is_a_child_at(other_id, death.year)
                    and not self.relation_types_between(person_id, other_id)
                ]
                if len(owners) == 1:
                    owner_id = owners[0]
                elif len(owners) > 1:
                    ambiguous_owners = sorted(owners, key=lambda pid: int(pid[1:]))
            reason = (
                "death-after-family" if family_after_death
                else "death-beyond-lifespan"
            )
            if owner_id is not None:
                self._transfer_death_facts(person_id, owner_id)
                owner = self._people[owner_id]
                # The owner branch is reachable only for the
                # death-after-family shape: that is the only shape with a
                # positively stated owner (see the docstring).
                source_note = (
                    "Family consistency pass moved this person's stated "
                    f"death ({death.year}) to {owner.display_name()}, the "
                    "same-named identity whose stated birth makes that year "
                    "a plausible age at death for it: every recorded family "
                    "event here follows the death by more than a generation "
                    "-- verify against the source documents."
                )
                owner_note = (
                    "Family consistency pass moved "
                    f"{person.display_name()}'s stated death ({death.year}) "
                    "onto this identity: it states a birth year that makes "
                    "that death plausible for this person and holds no "
                    "family of its own -- verify against the source "
                    "documents."
                )
                for recipient, note in ((person, source_note), (owner, owner_note)):
                    if note not in recipient.notes:
                        recipient.notes.append(note)
                self._record_consistency_change(
                    changes, logger,
                    action="relocate-death",
                    reason=reason,
                    person_id=person_id,
                    related_ids=(owner_id,),
                    birth_year=person.birth_year,
                    death_year=str(death.year),
                )
                continue

            withdrawn_year = self._withhold_death_facts(person_id)
            if withdrawn_year is None:  # defensive: the parse above succeeded
                continue
            if family_after_death:
                note = (
                    "Family consistency pass withheld this person's stated "
                    f"death ({withdrawn_year}): every recorded family event "
                    "follows it by more than a generation, so the death cannot "
                    "be this person's, and "
                    + (
                        f"{len(ambiguous_owners)} same-named identities could "
                        "own it -- it was not guessed"
                        if ambiguous_owners
                        else "no same-named identity could be identified as its "
                        "owner"
                    )
                    + " -- verify against the source documents."
                )
            else:
                note = (
                    "Family consistency pass withheld this person's stated "
                    f"death ({withdrawn_year}): the stated lifespan exceeds "
                    "the plausible maximum, so the death cannot be this "
                    "person's, and no same-named identity could be positively "
                    "identified as its owner -- verify against the source "
                    "documents."
                )
            if note not in person.notes:
                person.notes.append(note)
            self._record_consistency_change(
                changes, logger,
                action="withhold-death",
                reason=reason,
                person_id=person_id,
                related_ids=tuple(ambiguous_owners),
                birth_year=person.birth_year,
                death_year=withdrawn_year,
            )

    def _death_owner_is_a_child_at(self, other_id: str, death_year: int) -> bool:
        """Is this same-named identity positively a child at ``death_year``?

        The positive statement the relocation pass needs: a stated birth
        within ``MAX_CHILD_EVENT_LINK_YEARS`` of the death year (the window
        the child birth/death link already uses for one child's record pair),
        no death of its own, and no family structure -- a child who had a
        family of its own is not the infant whose death row this is. A missing
        birth year is silence, never an identification, so a bare same-named
        node is not an owner."""
        other = self._people[other_id]
        if other.death_year:
            return False
        birth_year = _extract_year(other.birth_year)
        if birth_year is None:
            return False
        if not (
            death_year - MAX_CHILD_EVENT_LINK_YEARS <= birth_year <= death_year
        ):
            return False
        return not self._has_family_structure(other_id)

    def _identity_key_groups(
        self, variant_table: VariantTable,
    ) -> dict[tuple[str, str], list[str]]:
        """People grouped by their canonical matchable name key, each group in
        deterministic id order. This is the same ``person_identity_key``
        vocabulary every identity decision uses; singleton groups are kept
        because a caller like the spouse repair must also be able to see that
        a name has no alternative identity."""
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
        for ids in groups.values():
            ids.sort(key=lambda pid: int(pid[1:]))
        return groups

    def _identity_groups(self, variant_table: VariantTable) -> list[list[str]]:
        """People grouped by their canonical matchable name key, in
        deterministic id order; singleton groups omitted. This is the same
        ``person_identity_key`` vocabulary every identity decision uses."""
        return [
            ids for ids in self._identity_key_groups(variant_table).values()
            if len(ids) > 1
        ]

    def _same_named_parent_child_in_group(
        self, keeper_id: str, duplicate_id: str, group_ids: list[str],
    ) -> bool:
        """True when merging these two candidates would fold a same-named
        PARENT (or child) into its own child (or parent).

        A same-named parent-child edge is positive structural evidence that
        two people are different (a person cannot be their own parent). The
        direct-pair check in ``_duplicate_merge_allowed`` only sees an edge
        between the two candidates; the measured M080/S03 shape has the
        dateless child split to ``distinct-from-{parent}`` while OTHER
        duplicate nodes of the parent sit in the same name group with no
        edge to the child. A content-equality merge of one of those parent
        duplicates into the child re-imports the parent's vitals and
        re-forms the father-as-own-child pair.

        The unsafe condition is content-specific: for a candidate X that is
        an endpoint of a same-named parent-child edge with R, the merge is
        refused only when the OTHER candidate's exported content equals
        R's. Merging a duplicate of the CHILD into the child (or a duplicate
        of the parent into the parent) stays allowed -- that is the ordinary
        duplicate collapse, and ``test_same_name_duplicate_rejoin`` /
        ``test_death_move_identity_guard`` pin it."""
        members = set(group_ids)
        if not members:
            return False
        _, children_by, parents_by = self._family_index()
        for candidate_id, other_id in (
            (keeper_id, duplicate_id), (duplicate_id, keeper_id),
        ):
            candidate = self._people.get(candidate_id)
            other = self._people.get(other_id)
            if candidate is None or other is None:
                continue
            other_content = self.person_stable_id(other)
            for related_id in (
                list(children_by.get(candidate_id, ()))
                + list(parents_by.get(candidate_id, ()))
            ):
                if related_id == other_id or related_id not in members:
                    continue
                related = self._people.get(related_id)
                if related is not None and self.person_stable_id(related) == other_content:
                    return True
        return False

    def _identity_fact_score(self, person_id: str) -> int:
        person = self._people[person_id]
        return sum(
            1 for value in (
                person.birth_year, person.birth_place, person.death_year,
                person.death_place, person.death_context,
            ) if value
        )

    def _edge_count(self, person_id: str) -> int:
        """Incident relationship ROW count for one person, from the shared
        family index (M073/S01).

        This used to scan every relationship per call. The duplicate-merge
        keeper tie-break calls it once per candidate PAIR inside a nested
        same-name loop, which made that pass O(pairs x edges); the index is
        built once per topology version instead. Self-edges contribute one
        row to the count, exactly as the scan did (it counted a row when
        either endpoint matched)."""
        self._family_index()
        return self._family_edge_counts.get(person_id, 0)

    @staticmethod
    def _has_vital_facts(person: Person) -> bool:
        return any(
            getattr(person, field_name) for field_name, _label in _VITAL_FIELD_LABELS
        )

    def _has_no_vital_facts(self, person_id: str) -> bool:
        return not self._has_vital_facts(self._people[person_id])

    def _family_index(
        self,
    ) -> tuple[dict[str, list[str]], dict[str, list[str]], dict[str, list[str]]]:
        """(person -> spouse ids, person -> child ids, person -> parent ids),
        rebuilt lazily when the topology version has moved on.

        ``spouses_of``/``children_of`` each scanned every relationship before
        M073/S01, which is the right cost for one call and quadratic for a
        pass that asks once per person. This index is the same information,
        built in one edge walk and keyed on ``_topology_version`` -- the D085
        invalidation signal every edge mutation already bumps -- so a stale
        index can never be served.

        The lists are RAW: one entry per relationship ROW, in insertion walk
        order, sorted by numeric id. Parallel evidence rows for the same pair
        therefore appear twice. That is deliberate -- the concurrent-union
        gate counts dated children and must dedupe by child itself (see
        ``_concurrent_union_evidence``), so collapsing rows here would change
        a repair decision. Public helpers that promise distinct ids dedupe at
        their own boundary.

        Both the parents half and ``_family_edge_counts`` come out of the
        same walk, so the per-person-degree question the duplicate-merge
        tie-break asks (``_edge_count``) is O(1) instead of one full scan per
        candidate pair. The counts include every relationship type and count
        ROWS, exactly like the scan they replace."""
        if self._family_index_version == self._topology_version:
            return self._family_spouses, self._family_children, self._family_parents
        spouses: dict[str, list[str]] = {}
        children: dict[str, list[str]] = {}
        parents: dict[str, list[str]] = {}
        edge_counts: dict[str, int] = {}
        for rel in self.relationships():
            edge_counts[rel.person_a] = edge_counts.get(rel.person_a, 0) + 1
            if rel.person_b != rel.person_a:
                edge_counts[rel.person_b] = edge_counts.get(rel.person_b, 0) + 1
            if rel.type == "spouse":
                spouses.setdefault(rel.person_a, []).append(rel.person_b)
                spouses.setdefault(rel.person_b, []).append(rel.person_a)
            elif rel.type == "parent-child":
                children.setdefault(rel.person_a, []).append(rel.person_b)
                parents.setdefault(rel.person_b, []).append(rel.person_a)
        for index in (spouses, children, parents):
            for ids in index.values():
                ids.sort(key=lambda pid: int(pid[1:]))
        self._family_spouses = spouses
        self._family_children = children
        self._family_parents = parents
        self._family_edge_counts = edge_counts
        self._family_index_version = self._topology_version
        return spouses, children, parents

    def _indexed_spouses_of(self, person_id: str) -> list[str]:
        return list(self._family_index()[0].get(person_id, ()))

    def _indexed_children_of(self, person_id: str) -> list[str]:
        return list(self._family_index()[1].get(person_id, ()))

    def _has_family_structure(self, person_id: str) -> bool:
        return bool(
            self._indexed_spouses_of(person_id)
            or self._indexed_children_of(person_id)
        )

    def _dated_family_event_years(self, person_id: str) -> list[int]:
        """The stated years of this person's recorded family events: each
        recorded marriage year and each child's stated birth year.

        A recorded marriage counts whether or not its spouse edge survived
        the crawl: ``record_marriage`` stores the union the source states for
        the pair, and the per-document gates routinely refuse the spouse
        *edge* while the marriage row itself is the positive statement that
        names this person as a participant (the measured 1848 infant shape:
        the marriage is recorded, the edge was rejected, and the child edges
        carry no birth year at all). Reading only linked spouses made the
        pass blind to exactly the family it exists to move.

        Undated events are simply absent -- a family that states no year
        anywhere cannot be judged against a death, and inventing a date
        would be a guess. Used by the death-before-family reattachment pass
        (where a family that starts after the death cannot be this person's)
        and by the duplicate-merge guard that keeps the two identities of
        that shape apart."""
        years: list[int] = []
        for marriage_year in self._recorded_marriage_years_by_person().get(
            person_id, (),
        ):
            if marriage_year is not None:
                years.append(marriage_year)
        for child_id in self._indexed_children_of(person_id):
            year = _extract_year(self._people[child_id].birth_year)
            if year is not None:
                years.append(year)
        return years

    def _plausible_family_event_years(
        self, person_id: str, birth_year: int,
    ) -> list[int]:
        """The dated family events that can be this person's own.

        ``_dated_family_event_years`` answers "is any family recorded for this
        person dated?", which is the right question everywhere else. This pass
        asks a different one: which of those events can plausibly be theirs at
        all? An event the person's own stated birth makes impossible -- a
        marriage before ``birth + MIN_MARRIAGE_AGE_YEARS``, a child born before
        ``birth + MIN_PARENT_CHILD_GAP_YEARS`` -- is a misattributed edge the
        chronological withhold pass rejects (sub-pass 11, INV-03), not evidence
        that part of the family is genuinely theirs.

        The distinction is load-bearing on the measured corpus: the 1848
        infant holds a b.1799 child edge (the coupled Michael shape) beside her
        1875 marriage, and reading that impossible edge as a pre-death family
        event shielded the whole family from this pass. Excluding it lets the
        pass judge the family the death actually contradicts, while the move
        itself still leaves that edge for sub-pass 11 to reject on its own
        arithmetic. An undated event stays absent, exactly as in
        ``_dated_family_event_years``.

        One recorded-union scan serves all callers (the same per-pass index
        ``_dated_family_event_years`` uses), so this stays O(edges)."""
        years: list[int] = []
        for marriage_year in self._recorded_marriage_years_by_person().get(
            person_id, (),
        ):
            if marriage_year is None:
                continue
            if marriage_year < birth_year + MIN_MARRIAGE_AGE_YEARS:
                continue
            years.append(marriage_year)
        for child_id in self._indexed_children_of(person_id):
            year = _extract_year(self._people[child_id].birth_year)
            if year is None:
                continue
            if year < birth_year + MIN_PARENT_CHILD_GAP_YEARS:
                continue
            years.append(year)
        return years

    def _recorded_marriage_years_by_person(self) -> dict[str, list[int | None]]:
        """``{person_id: [marriage year, ...]}`` from every recorded union.

        Built in one O(marriages) pass so the family-event projections do not
        rescan ``_marriages`` per person (the pass visits every person). Both
        endpoints of a union carry it: the source states that marriage for
        each of them, and the pair is recorded even when the spouse edge was
        refused. A union with no stated year keeps ``None`` so a caller that
        only needs the dated ones can filter once.

        M073/S02: the result is memoized on ``_marriage_version``. Every
        caller (the pass's per-person and per-candidate event projections)
        read it through ``.get(person_id)`` and iterate, so one shared map
        serves the whole pass -- the same lazy, version-keyed shape
        ``_family_index`` uses for the edge-derived helpers. Without the
        memo each ``_dated_family_event_years`` call rebuilt the whole map,
        which made the projection O(candidates x marriages)."""
        if self._marriage_years_version == self._marriage_version:
            return self._marriage_years_by_person
        by_person: dict[str, list[int | None]] = {}
        for key, (year, _place) in self._marriages.items():
            parsed = _extract_year(year)
            for person_id in key:
                by_person.setdefault(person_id, []).append(parsed)
        self._marriage_years_by_person = by_person
        self._marriage_years_version = self._marriage_version
        return by_person

    def _family_postdates_stated_death(self, person_id: str, other_id: str) -> bool:
        """Would merging these two same-named identities fuse a stated death
        with a family that the death makes impossible?

        Either person's stated death is compared with the union of the two
        identities' dated family events (a marriage year or a child's birth
        year). A family event more than one year after the death -- the same
        one-year posthumous allowance ``sanity`` applies -- means the family
        cannot belong to the dead person, so the pair is two people: the
        death-correct one and the one the family belongs to. Merging them
        would re-create the very contradiction the reattachment pass exists
        to remove (and would let a second reconcile call undo the move), so
        the merge is refused and both identities stay for a human."""
        years = (
            self._dated_family_event_years(person_id)
            + self._dated_family_event_years(other_id)
        )
        if not years:
            return False
        latest = max(years)
        for candidate_id in (person_id, other_id):
            death = parse_date(self._people[candidate_id].death_year)
            if death is not None and latest > death.year + 1:
                return True
        return False

    def _shares_family_neighbor(self, a_id: str, b_id: str) -> bool:
        return bool(
            set(self.spouses_of(a_id)) & set(self.spouses_of(b_id))
            or set(self.children_of(a_id)) & set(self.children_of(b_id))
        )

    def _birth_data_compatible(
        self, a_id: str, b_id: str, *,
        day_level_birth_tolerance: bool = False,
    ) -> bool:
        """Do two identities state the same birth data where both state
        any? A missing side is compatible; a stated pair must agree under the
        machinery's own comparisons (parsed components / normalize_place).

        ``day_level_birth_tolerance`` (M068/S03) relaxes only the DATE
        component: when True the two parsed dates need only agree on the YEAR,
        so a same-year day/month difference -- a transcription discrepancy
        between two sheets, not two people -- is compatible instead of a
        refusal. A different-year pair stays incompatible (the tolerance
        never widens years), and the place check and the ``_extract_year``
        fallback branch are unchanged. The separate
        ``keeper_year != duplicate_year`` refusal in
        ``_duplicate_merge_allowed`` (M060/S05) and that predicate's
        redundancy/anchor checks are untouched, so two data-bearing
        identities born the same year but holding their own families are
        still refused for redundancy, never merged by this tolerance alone.
        False (the default here) restores the pre-S03 year+month+day
        comparison exactly."""
        a, b = self._people[a_id], self._people[b_id]
        if a.birth_year and b.birth_year:
            left, right = parse_date(a.birth_year), parse_date(b.birth_year)
            if left is not None and right is not None:
                components = (
                    ("year",) if day_level_birth_tolerance
                    else ("year", "month", "day")
                )
                if not _date_components_agree(left, right, components):
                    return False
            elif _extract_year(a.birth_year) != _extract_year(b.birth_year):
                return False
        if a.birth_place and b.birth_place:
            if normalize_place(a.birth_place) != normalize_place(b.birth_place):
                return False
        return True

    def _birth_data_positively_agrees(self, a_id: str, b_id: str) -> bool:
        """Do two identities POSITIVELY state the same birth datum?

        Stricter than ``_birth_data_compatible``: at least one birth datum
        (year or place) must be stated on BOTH sides and compare equal under
        the machinery's own comparisons (``_extract_year`` /
        ``normalize_place``). A datum missing on either side is silence, not
        agreement, so two identities that state only a bare name never
        vouch for each other. A stated-but-different datum is disagreement
        and likewise fails. Used where a same-name identity's family
        structure is borrowed (the death-move parent harvest), never where a
        missing side is genuinely no evidence at all (duplicate merge)."""
        a, b = self._people[a_id], self._people[b_id]
        if a.birth_year and b.birth_year:
            left = _extract_year(a.birth_year)
            right = _extract_year(b.birth_year)
            if left is not None and right is not None and left == right:
                return True
        if a.birth_place and b.birth_place:
            if normalize_place(a.birth_place) == normalize_place(b.birth_place):
                return True
        return False

    def _states_only_agreed_vital_facts(
        self, subset_id: str, superset_id: str,
    ) -> bool:
        """Is ``subset_id``'s vital data an agreeing restatement of
        ``superset_id``'s?

        True only when the subset states at least one vital field and every
        field it states is ALSO stated by the other side with an agreeing
        reading, compared at the same field granularity ("birth year",
        "birth place", ...) ``_has_vital_facts`` uses and through the
        machinery's own comparisons (``_extract_year``, ``normalize_place``,
        ``DeathContext.display_value``).

        The asymmetry is the point (M064/S02): a bare restatement of the
        survivor's data adds no account of a second person, so it must not
        be counted as a competing data-bearing identity. A field the subset
        states and the other side does not -- a borrowed death, a foreign
        death place, a second war context -- is a datum the survivor lacks,
        i.e. new information about a person: not a restatement, and
        ``False``. A same-year date at higher precision ("21 Feb 1882"
        against "1882") is the same field reading, not a second datum.
        """
        subset = self._people[subset_id]
        superset = self._people[superset_id]
        stated = 0
        for field_name, _label in _VITAL_FIELD_LABELS:
            value = getattr(subset, field_name)
            if not value:
                continue
            stated += 1
            other = getattr(superset, field_name)
            if not other:
                return False
            if not self._vital_values_agree(field_name, value, other):
                return False
        return stated > 0

    @staticmethod
    def _vital_values_agree(field_name: str, left, right) -> bool:
        """Do two STATED vital values read as the same datum?

        The machinery's own comparisons, never a similarity measure: years
        through ``_extract_year`` (a same-year higher-precision date is the
        same reading), places through ``normalize_place``, a war context
        through ``DeathContext.display_value``. A field with no comparison
        here is not agreement -- fail closed rather than assume."""
        if field_name in ("birth_year", "death_year"):
            left_year = _extract_year(left)
            right_year = _extract_year(right)
            return (
                left_year is not None
                and right_year is not None
                and left_year == right_year
            )
        if field_name in ("birth_place", "death_place"):
            return normalize_place(left) == normalize_place(right)
        if field_name == "death_context":
            return left.display_value() == right.display_value()
        return False

    def _restatement_blocked_by_new_data(
        self, first_id: str, second_id: str, group_ids: list[str],
    ) -> list[str]:
        """The one-sided vital facts that keep this same-name pair split.

        Returns the labels of the vital fields ONE side states and the other
        does not, when the pair is the M064/S02 near miss of the agreeing
        restatement: both sides are data-bearing, every field they BOTH state
        agrees under the machinery's own comparisons, they share no parent
        and no relative, and not both hold a family -- yet one side also
        states a datum the other lacks (a borrowed death, a foreign place),
        so the pair is two accounts of a person rather than one restated.

        Empty list for every other shape: a contradiction (two different
        stated birth years), a pair with a parent or a shared spouse/child,
        a pair where both sides hold their own family (refused for
        redundancy, not for data), a pair whose fields do not overlap at all
        (no agreement to restate), and a group holding a third distinct
        account. Read-only; the reconcile pass turns a non-empty answer into
        the INV-03 note and the DEBUG ledger line.
        """
        if first_id == second_id:
            return []
        if self.relation_types_between(first_id, second_id):
            return []
        first, second = self._people[first_id], self._people[second_id]
        if not (
            self._has_vital_facts(first) and self._has_vital_facts(second)
        ):
            return []
        if self.parents_of(first_id) or self.parents_of(second_id):
            return []
        if self._shares_family_neighbor(first_id, second_id):
            return []
        if (
            self._has_family_structure(first_id)
            and self._has_family_structure(second_id)
        ):
            return []
        shared = 0
        one_sided: list[str] = []
        for field_name, label in _VITAL_FIELD_LABELS:
            left = getattr(first, field_name)
            right = getattr(second, field_name)
            if left and right:
                if not self._vital_values_agree(field_name, left, right):
                    return []
                shared += 1
            elif left or right:
                one_sided.append(label)
        if not shared or not one_sided:
            return []
        # A third data-bearing identity that is not a restatement of either
        # side is a second account: the pair is refused for THAT reason, so a
        # note blaming one-sided data would name the wrong cause.
        for person_id in group_ids:
            if person_id in (first_id, second_id):
                continue
            if not self._has_vital_facts(self._people[person_id]):
                continue
            if self._states_only_agreed_vital_facts(person_id, first_id):
                continue
            if self._states_only_agreed_vital_facts(person_id, second_id):
                continue
            return []
        return one_sided

    @staticmethod
    def _withheld_restatement_note(field_labels: list[str]) -> str:
        """The INV-03 note for a same-name pair the merge keeps split because
        one side states a vital datum the other lacks.

        Names the field labels and never a name, a place value or a document
        path: the note must be safe to paste into a bug report verbatim
        (INV-05), and the pair is same-named so a name would not disambiguate
        them anyway."""
        stated = ", ".join(field_labels)
        return (
            "Identity kept distinct from another same-named person: their "
            "stated vital facts agree on every field both state, but one "
            "side also states something the other does not "
            f"({stated}) -- new information about a person, not a "
            "restatement of one -- verify against the source documents."
        )

    def _note_withheld_duplicate_restatements(
        self, variant_table: VariantTable, logger: logging.Logger,
    ) -> None:
        """Record, on both nodes, why a near-miss same-name pair stays split.

        ``_merge_duplicate_identities`` refuses to collapse a duplicate that
        adds a vital datum the keeper lacks; without this pass that refusal
        is silent and a reviewer sees two same-named nodes with no reason.
        INV-03 shape: the people stay, the WITHHELD merge gets the note. The
        DEBUG ledger line carries ids, the action/reason and the stated years
        only (the ordinary ``[family-consistency]`` vocabulary), so the
        refusal is as observable as a merge. Only a newly appended note logs,
        so a second reconcile call on an unchanged graph is quiet.
        """
        for group_ids in self._identity_groups(variant_table):
            present = [pid for pid in group_ids if pid in self._people]
            for index, first_id in enumerate(present):
                for second_id in present[index + 1:]:
                    field_labels = self._restatement_blocked_by_new_data(
                        first_id, second_id, present,
                    )
                    if not field_labels:
                        continue
                    note = self._withheld_restatement_note(field_labels)
                    noted = False
                    for person_id in (first_id, second_id):
                        person = self._people[person_id]
                        if note in person.notes:
                            continue
                        person.notes.append(note)
                        noted = True
                    if not noted:
                        continue
                    logger.debug(
                        "[family-consistency] action=withhold-merge "
                        "reason=duplicate-vital-datum person=%s related=%s "
                        "birth=%s death=%s",
                        first_id,
                        second_id,
                        self._people[first_id].birth_year or "-",
                        self._people[first_id].death_year or "-",
                    )

    def _one_agreeing_vital_account(
        self, first_id: str, second_id: str, data_bearing: list[str],
    ) -> bool:
        """Are this group's data-bearing identities ONE account plus its
        agreeing restatements?

        The pair must itself stand in the restatement relation (one side
        states only vital data the other also states), and every OTHER
        data-bearing identity in the group must restate one of the pair.
        Then there is no choice between two accounts of different people --
        only one account exists -- which is the licence the bare-hollow
        refusal (INV-02) exists to withhold. A third identity stating a
        datum the pair does not (a different birth place, a foreign death)
        is a distinct account, so the pair stays refused."""
        if not (
            self._states_only_agreed_vital_facts(first_id, second_id)
            or self._states_only_agreed_vital_facts(second_id, first_id)
        ):
            return False
        for person_id in data_bearing:
            if person_id in (first_id, second_id):
                continue
            if self._states_only_agreed_vital_facts(person_id, first_id):
                continue
            if self._states_only_agreed_vital_facts(person_id, second_id):
                continue
            return False
        return True

    def _death_data_compatible(self, a_id: str, b_id: str) -> bool:
        """Two identities may be one person only when they do not state two
        different dated death events (the R099 split signal). A missing side
        is compatible.

        M091 adds the date-less 'died' vs dated-death shape: a family-sheet
        child who 'died' (no date) and a same-named adult with a dated death
        are two people, the same signal the routing split uses -- the
        duplicate merge must not re-fuse them."""
        a, b = self._people[a_id], self._people[b_id]
        if a.death_year and b.death_year and _distinct_dated_death_events(
            a.death_year, b.death_year
        ):
            return False
        if a.death_place and b.death_place:
            if normalize_place(a.death_place) != normalize_place(b.death_place):
                return False
        if _date_less_died_vs_dated_death(
            a.death_context, a.death_year, b.death_context, b.death_year,
        ):
            return False
        return True

    def _recorded_parent_statements_agree(self, a_id: str, b_id: str) -> bool:
        """Do two identities carry the SAME complete parent statement pair?

        The residual-merge evidence for M068/S03: the duplicate-merge
        predicate otherwise compares parent sets by resolved NODE ids, so two
        same-named children whose rows state exactly the same two parents but
        whose parent nodes duplicated are refused as "different parents" and
        stay split forever. This is the same persistence the mint guard reads
        (``_recorded_parent_statements``), never re-derived from the nodes.

        Both sides must be complete: a non-None statement set holding at
        least ``MAX_PARENTS_PER_CHILD`` statements. Incompleteness -- the
        person is not on the parent-child graph, or any recorded parent edge
        lost its statement -- reads None and returns False, so the caller
        keeps the pre-S03 node-id refusal exactly (MEM1172: absence of
        evidence must never become a merge). An empty statement set is "no
        parents recorded", likewise not evidence of sameness."""
        if a_id == b_id:
            return False
        left = self._recorded_parent_statements(a_id)
        right = self._recorded_parent_statements(b_id)
        if left is None or right is None:
            return False
        if len(left) < MAX_PARENTS_PER_CHILD or len(right) < MAX_PARENTS_PER_CHILD:
            return False
        return left == right

    def _holds_fused_spouse_evidence(self, first_id: str, second_id: str) -> bool:
        """Would merging these two identities put two different-generation
        unions back on one person?

        The structural inverse of ``split_fused_spouses``: the combined
        spouse set (both identities' spouses, deduped) contains a pair whose
        stated birth years conflict under ``_spouse_years_conflict`` (more
        than ``CONFLICTING_YEAR_GAP_THRESHOLD`` apart). That pair is the only
        signal left once two same-named people have been fused -- their own
        birth data is gone, their spouses' is not -- so the duplicate merge
        must never reunite the clusters the split pass just separated. A
        missing year conflicts with nothing (the ordinary remarriage case).
        Read-only; no counters are bumped."""
        spouse_ids: list[str] = []
        for person_id in (first_id, second_id):
            for spouse_id in self.spouses_of(person_id):
                if spouse_id not in spouse_ids:
                    spouse_ids.append(spouse_id)
        for index, spouse_a in enumerate(spouse_ids):
            for spouse_b in spouse_ids[index + 1:]:
                if _spouse_years_conflict(
                    self._people[spouse_a].birth_year,
                    self._people[spouse_b].birth_year,
                ):
                    return True
        return False

    def _cross_year_day_month_spouse_pair(
        self, first_id: str, second_id: str,
    ) -> bool:
        """Is this same-name pair one person recorded one year apart at the
        same day and month, with the same recorded spouse? (M075/S02, docs
        section 86 item 1.)

        The measured shape is a grandson recorded twice -- b. 18 Dec 1910 on
        his own sheet and b. 18 Dec 1911 on his father's children list -- with
        the same wife on both rows. Neither node is hollow: each names the
        same full day and month and the same partner, and only the year
        differs, so the ordinary duplicate-merge year refusal (M060/S05)
        leaves two nodes for one person. This predicate is the narrow licence
        to collapse them, and every clause is positive evidence:

        * both sides state a COMPLETE date (year, month and day); a bare year
          or a partial date is silence, never agreement;
        * the month and the day are EQUAL (a differing day/month is the
          section 81 shape and stays outside this rule);
        * the years differ by at least one and at most
          ``MAX_CROSS_YEAR_DAY_MONTH_DELTA`` (a single year boundary);
        * the pair shares at least one recorded spouse identity -- the
          partner the source names on both rows;
        * a place stated on both sides does not contradict
          (``normalize_place``).

        Read-only; no counters are bumped. The caller still runs every other
        duplicate-merge guard, so a concurrent-union or fused-spouse marker, a
        distinct dated death, a conflicting parent pair or a non-redundant
        duplicate still refuses the merge.
        """
        first = self._people[first_id]
        second = self._people[second_id]
        first_date = parse_date(first.birth_year) if first.birth_year else None
        second_date = parse_date(second.birth_year) if second.birth_year else None
        if first_date is None or second_date is None:
            return False
        if None in (first_date.year, first_date.month, first_date.day):
            return False
        if None in (second_date.year, second_date.month, second_date.day):
            return False
        if (first_date.month, first_date.day) != (second_date.month, second_date.day):
            return False
        year_gap = abs(first_date.year - second_date.year)
        if not 0 < year_gap <= MAX_CROSS_YEAR_DAY_MONTH_DELTA:
            return False
        if not (
            set(self._indexed_spouses_of(first_id))
            & set(self._indexed_spouses_of(second_id))
        ):
            return False
        if first.birth_place and second.birth_place:
            if normalize_place(first.birth_place) != normalize_place(second.birth_place):
                return False
        return True

    # ------------------------------------------------------------------
    # Same-content duplicate evidence (M077)
    # ------------------------------------------------------------------

    def _identity_name_key(
        self, person_id: str, variant_table: VariantTable,
    ) -> tuple[str, str] | None:
        """The canonical matchable ``(given, surname)`` key for one node.

        ``None`` for a missing person or a D-08 partial name -- the same
        never-match-on-one-name-part rule ``person_identity_key`` applies
        everywhere else."""
        person = self._people.get(person_id)
        if person is None:
            return None
        key = person_identity_key(
            normalize_display_casing(person.primary_given),
            normalize_display_casing(person.primary_surname),
            variant_table,
        )
        if not key.is_matchable:
            return None
        return key.given, key.surname

    def _parent_name_keys(
        self, person_id: str, variant_table: VariantTable,
    ) -> set[tuple[str, str]]:
        """The canonical name keys of one node's recorded parents.

        Read through the shared family index, so this is the same parent
        data every other per-person helper sees. A parent whose own name is
        not matchable (D-08) contributes nothing: a partial name cannot
        prove a parent shared with another node."""
        keys: set[tuple[str, str]] = set()
        for parent_id in self.parents_of(person_id):
            parent = self._people.get(parent_id)
            if parent is None:
                continue
            key = person_identity_key(
                normalize_display_casing(parent.primary_given),
                normalize_display_casing(parent.primary_surname),
                variant_table,
            )
            if key.is_matchable:
                keys.add((key.given, key.surname))
        return keys

    @staticmethod
    def _parent_name_sets_compatible(
        left: set[tuple[str, str]], right: set[tuple[str, str]],
    ) -> bool:
        """Is one recorded parent set missing data rather than a different
        statement?

        An empty side is silence; a nested side is a dropped cell (the
        parent the other node states is the same person, so the sets are
        one statement with a cell missing); an equal set is the same pair.
        Two non-empty sets that overlap only partly -- a stated different
        parent -- are the INV-02 different-parent bucket and are never
        treated as missing data here."""
        if not left or not right:
            return True
        return left <= right or right <= left

    @staticmethod
    def _full_date_equal(left: str | None, right: str | None) -> bool:
        """Do two stated dates agree on year, month AND day?

        Positive identity evidence only: a partial date (a bare year or
        year+month) is not a full match. Places are compared separately by
        ``_birth_data_compatible``."""
        if not left or not right:
            return False
        left_date, right_date = parse_date(left), parse_date(right)
        if left_date is None or right_date is None:
            return False
        return (
            left_date.year == right_date.year
            and left_date.month is not None
            and right_date.month is not None
            and left_date.day is not None
            and right_date.day is not None
            and left_date.month == right_date.month
            and left_date.day == right_date.day
        )

    def _union_halves(self, first_id: str, second_id: str) -> bool:
        """Are the two nodes' recorded families the two halves of ONE union?

        The measured shape: one duplicate holds the children (their co-parent
        recorded) and the other holds the spouse edge to that same co-parent.
        Four structural links, any one sufficient, all read from the
        source's own recorded edges:

        * a shared spouse or a shared child;
        * a spouse of one is a recorded parent of the other's child;
        * one node's child names the other node's spouse as its other
          parent (the split-spouse shape).

        No name comparison and no similarity measure participates."""
        first_spouses = set(self.spouses_of(first_id))
        second_spouses = set(self.spouses_of(second_id))
        first_children = set(self.children_of(first_id))
        second_children = set(self.children_of(second_id))
        if first_spouses & second_spouses or first_children & second_children:
            return True
        for spouse_id in first_spouses:
            if set(self.children_of(spouse_id)) & second_children:
                return True
        for spouse_id in second_spouses:
            if set(self.children_of(spouse_id)) & first_children:
                return True
        for child_id in first_children:
            if second_spouses & set(self.parents_of(child_id)):
                return True
        for child_id in second_children:
            if first_spouses & set(self.parents_of(child_id)):
                return True
        return False

    def _third_account_conflicts(
        self, fragment_id: str, account_id: str, group_ids: list[str],
    ) -> bool:
        """Would collapsing this fragment onto this account be a guess
        between two accounts?

        A third data-bearing identity in the same name group that is
        COMPATIBLE with the fragment's stated data and CONTRADICTS the
        account's is a second account the fragment could equally restate.
        Merging then would pick one of them -- the INV-02 guess the legacy
        predicate's ``_one_agreeing_vital_account`` guard already refuses.
        A third identity that agrees with the account (or lacks vital data)
        is not a competing reading and does not block the merge."""
        for other_id in group_ids:
            if other_id in (fragment_id, account_id):
                continue
            other = self._people.get(other_id)
            if other is None or not self._has_vital_facts(other):
                continue
            if not self._birth_data_compatible(
                fragment_id, other_id, day_level_birth_tolerance=True,
            ):
                continue
            if not self._birth_data_compatible(
                account_id, other_id, day_level_birth_tolerance=True,
            ):
                return True
        return False

    @staticmethod
    def _spouse_birth_gap_implausible(keeper: Person, spouse: Person) -> bool:
        """Could these two stated birth years not be one marriage?

        Used only when a duplicate merge would MOVE a spouse edge onto the
        survivor. A missing year on either side is silence and never
        withholds; a gap past ``MAX_MOVED_SPOUSE_BIRTH_GAP_YEARS`` cannot be
        one marriage, so the edge is withheld rather than created (INV-03).
        An ordinary wide-age-gap marriage sits far below the bound."""
        keeper_year = _extract_year(keeper.birth_year)
        spouse_year = _extract_year(spouse.birth_year)
        if keeper_year is None or spouse_year is None:
            return False
        return abs(keeper_year - spouse_year) > MAX_MOVED_SPOUSE_BIRTH_GAP_YEARS

    def _only_implausible_spouse_family(self, person_id: str) -> bool:
        """Is this node's only recorded family an impossible spouse edge?

        The measured shape: a same-named fragment minted by the grandparent
        derivation carries one spouse edge to a partner born more than a
        generation away, and no children of its own. That edge cannot be one
        marriage (the same bound the moved-edge withhold uses), so the node
        has no independent family to keep it apart from the account it
        duplicates. A node with children, no spouse, or a plausible spouse is
        not this shape."""
        person = self._people.get(person_id)
        if person is None or self.children_of(person_id):
            return False
        spouses = self.spouses_of(person_id)
        if len(spouses) != 1:
            return False
        spouse = self._people.get(spouses[0])
        return spouse is not None and self._spouse_birth_gap_implausible(
            person, spouse,
        )

    def _identity_evidence(
        self, keeper_id: str, duplicate_id: str, group_ids: list[str],
        variant_table: VariantTable, *,
        day_level_birth_tolerance: bool = True,
    ) -> str | None:
        """The positive link proving two same-name identities are one
        person's records, or ``None`` when they stay split.

        This is the single decision the same-content duplicate collapse is
        built on (M077). It never compares name spellings by similarity: the
        name keys must be canonically EQUAL (the curated variant table is the
        only spelling authority), and then exactly one of three positive
        evidence classes is required:

        ``IDENTITY_EVIDENCE_EXACT``
            identical complete birth date (year, month, day) and a
            compatible stated place;
        ``IDENTITY_EVIDENCE_FRAGMENT``
            one side has no recorded family of its own and its recorded
            parent name keys are a subset of the other's (a dropped cell,
            not a different statement), or both are family-less with a
            shared recorded parent name; and
        ``IDENTITY_EVIDENCE_UNION``
            two family-bearing identities whose recorded families are the
            two halves of one union (``_union_halves``).

        The machinery's existing statements of two people are checked first
        and always refuse: a direct relationship edge, a concurrent-union
        split, a family that postdates a stated death, two distinct dated
        death events, and two stated different sexes. Birth data and parent
        names must also be compatible (missing is silence, a stated
        difference is refusal), and a same-year-only pair never merges across
        differing years.

        A FRAGMENT pair is additionally refused when a third data-bearing
        identity could equally be the account the fragment restates
        (``_third_account_conflicts``): the merge must be the only reading,
        not a pick between two."""
        if keeper_id == duplicate_id:
            return None
        keeper = self._people.get(keeper_id)
        duplicate = self._people.get(duplicate_id)
        if keeper is None or duplicate is None:
            return None
        if self._same_named_parent_child_in_group(keeper_id, duplicate_id, group_ids):
            return None
        keeper_key = self._identity_name_key(keeper_id, variant_table)
        duplicate_key = self._identity_name_key(duplicate_id, variant_table)
        if keeper_key is None or duplicate_key is None or keeper_key != duplicate_key:
            return None
        if self.relation_types_between(keeper_id, duplicate_id):
            return None
        if self._holds_concurrent_union_evidence(keeper_id, duplicate_id):
            return None
        if self._family_postdates_stated_death(keeper_id, duplicate_id):
            return None
        if not self._death_data_compatible(keeper_id, duplicate_id):
            return None
        if keeper.sex and duplicate.sex and keeper.sex != duplicate.sex:
            return None
        # The child birth/death event-linking pass (M050) owns the shape where
        # one node states only a birth and the other only a death: it has the
        # death-after-birth window and the "exactly one death identity"
        # ambiguity rule. Do not pre-empt it with a generic duplicate merge;
        # if its guards decline, both records stay separate (INV-02).
        keeper_birth = bool(keeper.birth_year or keeper.birth_place)
        keeper_death = bool(
            keeper.death_year or keeper.death_place or keeper.death_context
        )
        duplicate_birth = bool(duplicate.birth_year or duplicate.birth_place)
        duplicate_death = bool(
            duplicate.death_year or duplicate.death_place or duplicate.death_context
        )
        if (
            (keeper_birth and not keeper_death
             and duplicate_death and not duplicate_birth)
            or (duplicate_birth and not duplicate_death
                and keeper_death and not keeper_birth)
        ):
            return None
        if not self._birth_data_compatible(
            keeper_id, duplicate_id,
            day_level_birth_tolerance=day_level_birth_tolerance,
        ):
            return None
        keeper_year = _extract_year(keeper.birth_year)
        duplicate_year = _extract_year(duplicate.birth_year)
        if (
            keeper_year is not None
            and duplicate_year is not None
            and keeper_year != duplicate_year
        ):
            return None
        keeper_parents = self._parent_name_keys(keeper_id, variant_table)
        duplicate_parents = self._parent_name_keys(duplicate_id, variant_table)
        if not self._parent_name_sets_compatible(keeper_parents, duplicate_parents):
            return None
        keeper_family = self._has_family_structure(keeper_id)
        duplicate_family = self._has_family_structure(duplicate_id)
        union = self._union_halves(keeper_id, duplicate_id)
        full_date_equal = self._full_date_equal(
            keeper.birth_year, duplicate.birth_year,
        )
        if keeper_family and duplicate_family and not union:
            # Two surviving accounts with their own disjoint families are two
            # people, exactly as the legacy redundancy gate decides -- UNLESS
            # one side's only family structure is a generation-impossible
            # spouse edge. That is not a second family; it is the measured
            # grandparent-derivation artifact, and the merge withholds it
            # rather than carrying it onto the survivor.
            if not (
                full_date_equal
                and (
                    self._only_implausible_spouse_family(keeper_id)
                    or self._only_implausible_spouse_family(duplicate_id)
                )
            ):
                return None
        shared_parent = bool(keeper_parents & duplicate_parents)
        if not (full_date_equal or shared_parent or union):
            return None
        if keeper_family and not duplicate_family:
            fragment_id, account_id = duplicate_id, keeper_id
        elif duplicate_family and not keeper_family:
            fragment_id, account_id = keeper_id, duplicate_id
        else:
            fragment_id, account_id = (
                (duplicate_id, keeper_id)
                if self._identity_fact_score(duplicate_id)
                <= self._identity_fact_score(keeper_id)
                else (keeper_id, duplicate_id)
            )
        if not union:
            fragment_parents = (
                keeper_parents if fragment_id == keeper_id else duplicate_parents
            )
            account_parents = (
                keeper_parents if account_id == keeper_id else duplicate_parents
            )
            # The fragment may be MISSING a parent cell, never CARRY an extra
            # one: a parent the account does not state is a different-parent
            # statement (or a structurally invalid third parent), not a
            # dropped edge. Only the subset direction is missing data.
            if (
                fragment_parents
                and account_parents
                and not fragment_parents <= account_parents
            ):
                return None
        if not union and self._third_account_conflicts(
            fragment_id, account_id, group_ids,
        ):
            return None
        if full_date_equal:
            return IDENTITY_EVIDENCE_EXACT
        if union:
            return IDENTITY_EVIDENCE_UNION
        return IDENTITY_EVIDENCE_FRAGMENT

    def _duplicate_merge_allowed(
        self, keeper_id: str, duplicate_id: str, group_ids: list[str],
        *, residual_same_statement_merge: bool = True,
        day_level_birth_tolerance: bool = True,
        variant_table: VariantTable | None = None,
        same_content_duplicate_merge: bool = True,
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
        guess (INV-02) -- except for the one evidenced shape where the two
        data-bearing identities are one account and its agreeing
        restatement (``_states_only_agreed_vital_facts``: the duplicate
        states only vital data the keeper also states).

        M068/S03 relaxes only the parent-set requirement: two non-empty parent
        sets that differ by resolved NODE id are one person restated when both
        sides carry the same complete parent statement pair
        (``_recorded_parent_statements_agree``), so the refusal is skipped and
        the remaining checks still decide. ``residual_same_statement_merge``
        False restores the pre-S03 refusal exactly. The concurrent-union and
        fused-spouse marker guards are unconditional.

        M068/S03 also adds ``day_level_birth_tolerance``: when True the birth
        DATE component is compared on the YEAR only (see
        ``_birth_data_compatible``), so a same-year day/month discrepancy no
        longer refuses the pair. It relaxes nothing else -- the separate
        same-year refusal (M060/S05) and the redundancy/anchor checks below
        still decide, and the marker guards run first. False restores the
        pre-S03 year+month+day comparison exactly.

        M075/S02 adds one narrow licence to the M060/S05 same-year refusal:
        a pair that states the SAME day and month, whose years differ by at
        most ``MAX_CROSS_YEAR_DAY_MONTH_DELTA`` (one), and that shares a
        recorded spouse may collapse (``_cross_year_day_month_spouse_pair``).
        That relaxation skips only the birth-date comparison and the
        same-year refusal; the marker guards run first, and the death,
        parent-set, anchor and redundancy checks still decide. The losing
        year survives on the keeper as a non-winning statement and a review
        note records the collapse.

        M077 adds the evidence-based same-content route ahead of this legacy
        body: ``_identity_evidence`` names the positive link (exact content,
        a dropped-parent fragment, or the two halves of one union) and the
        hard guards are re-checked there, so an evidenced pair merges even
        when the legacy parent-set/redundancy clauses would refuse it.
        ``same_content_duplicate_merge=False`` (the field rollback) restores
        the legacy body exactly; the route is also skipped when
        ``residual_same_statement_merge`` is False, so that older rollback
        keeps restoring the pre-M068/S03 decision in full."""
        if keeper_id == duplicate_id:
            return False
        if self._same_named_parent_child_in_group(keeper_id, duplicate_id, group_ids):
            return False
        if same_content_duplicate_merge and residual_same_statement_merge:
            table = variant_table or _shipped_variant_table()
            if self._identity_evidence(
                keeper_id, duplicate_id, group_ids, table,
                day_level_birth_tolerance=day_level_birth_tolerance,
            ) is not None:
                return True
        if self.relation_types_between(keeper_id, duplicate_id):
            return False
        # M061/S02: two identities that each hold their own union, with the
        # two unions' dated childbearing windows interleaving (or sharing more
        # than one year), are the concurrent-union father shape the split pass
        # deliberately created. Collapsing them would put one man's two
        # simultaneous families back on one node -- and would silently undo
        # ``_split_concurrent_union_fathers``, whose duplicate merge runs
        # BEFORE it on the next reconcile call. The same conservative
        # predicate as the split decides, so the pair stays split for a human.
        if self._holds_concurrent_union_evidence(keeper_id, duplicate_id):
            return False
        # M068/S03: the same shape for the FUSED-SPOUSE split (M035/S01).
        # Two identities whose combined spouses state birth years more than
        # CONFLICTING_YEAR_GAP_THRESHOLD apart are two same-named people, each
        # married to a different generation; merging them would re-fuse the
        # clusters ``split_fused_spouses`` separated. Unconditional -- no
        # field rollback relaxes this marker.
        if self._holds_fused_spouse_evidence(keeper_id, duplicate_id):
            return False
        # M075/S02: the one year-differing pair that is still one person. The
        # predicate is deliberately narrow (same day, same month, a single
        # year of drift, one shared recorded spouse) and it relaxes ONLY the
        # birth-date comparison and the M060/S05 same-year refusal below.
        # Every other guard -- markers, death data, parent set, anchor,
        # redundancy -- still decides.
        cross_year_pair = self._cross_year_day_month_spouse_pair(
            keeper_id, duplicate_id,
        )
        if not cross_year_pair and not self._birth_data_compatible(
            keeper_id, duplicate_id,
            day_level_birth_tolerance=day_level_birth_tolerance,
        ):
            return False
        # M060/S05: two identities that each STATE a birth year are only a
        # duplicate when the years are the same. ``_birth_data_compatible``
        # deliberately tolerates a gap inside CONFLICTING_YEAR_GAP_THRESHOLD
        # (18) because a stated difference usually is calendar/typo drift --
        # but that tolerance decides whether a MERGE is allowed, and a merge
        # is irreversible for two real people. The measured shape is two
        # same-named sons of one couple (1882 and 1888, same parents): the
        # 1888 node is minted from its own register row, the family rows of
        # both resolve onto the 1882 default, the 1888 node is then childless
        # by construction and this pass collapsed it as a hollow duplicate.
        # A same-year pair (the intentional P27/P4873 collapse) is unaffected;
        # a data-less node is unaffected, because it states no year to
        # disagree with.
        keeper_year = _extract_year(self._people[keeper_id].birth_year)
        duplicate_year = _extract_year(self._people[duplicate_id].birth_year)
        if (
            not cross_year_pair
            and keeper_year is not None
            and duplicate_year is not None
            and keeper_year != duplicate_year
        ):
            return False
        if not self._death_data_compatible(keeper_id, duplicate_id):
            return False
        # M060/S06: a stated death that precedes the family a same-named
        # identity holds is the death-before-family shape, not a duplicate.
        # Collapsing the pair would put an impossible death back on a family
        # (and would silently undo ``_reattach_death_before_family_edges`` on
        # the next reconcile call), so the pair stays split for a human.
        if self._family_postdates_stated_death(keeper_id, duplicate_id):
            return False
        keeper_parents = set(self.parents_of(keeper_id))
        duplicate_parents = set(self.parents_of(duplicate_id))
        # An empty parent set is missing data, not a conflicting statement;
        # two non-empty sets must agree exactly, except that a hollow
        # restatement may carry only a subset of the survivor's parents
        # (e.g. the death row's child candidate saw only the father side).
        # M068/S03: a pure NODE-id difference is not a different parent
        # statement -- when both sides carry the same complete statement pair
        # the pair is one person restated, so the refusal is skipped and the
        # rest of the predicate (vital compatibility, anchor, redundancy,
        # markers) still decides. ``residual_same_statement_merge`` False
        # restores the pre-S03 refusal exactly; a subset difference stays
        # node-id based either way.
        if keeper_parents and duplicate_parents and keeper_parents != duplicate_parents:
            statements_agree = (
                residual_same_statement_merge
                and self._recorded_parent_statements_agree(keeper_id, duplicate_id)
            )
            if not statements_agree:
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
            if len(data_bearing) > 1 and not self._one_agreeing_vital_account(
                keeper_id, duplicate_id, data_bearing,
            ):
                # A bare same-name node beside two data-bearing people is not
                # enough evidence to pick which one it restates. M064/S02:
                # the refusal is lifted only when the group holds ONE account
                # plus agreeing restatements of it (a duplicate whose own
                # vital data is a subset of the other side's, on every field
                # it states) -- a restatement adds no account of a second
                # person, while a twin that ADDS a datum the other side lacks
                # (a borrowed death, a foreign place) is refused by the subset
                # helper itself.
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
        *, residual_same_statement_merge: bool = True,
        day_level_birth_tolerance: bool = True,
        same_content_duplicate_merge: bool = True,
        only_person_ids: frozenset[str] | None = None,
    ) -> None:
        """Collapse the duplicate same-named nodes the family rules prove are
        one person (see ``_duplicate_merge_allowed``), preserving the keeper
        with the most independent facts.

        ``residual_same_statement_merge`` threads the S03 parent-statement
        relaxation into the predicate; False restores the pre-S03 node-id
        parent-set refusal exactly. ``day_level_birth_tolerance`` threads the
        S03 same-year date relaxation; False restores the pre-S03
        year+month+day comparison exactly. ``same_content_duplicate_merge``
        (M077) threads the evidence-based same-content route and its field
        rollback; False restores the legacy predicate exactly.

        ``only_person_ids`` restricts the walk to the name groups those
        identities belong to (M094/S02 T03): the post-crawl register
        parent-pair completion makes a pair evidence-equal only AFTER the
        consistency pass has returned, so the caller re-asks this same
        predicate over exactly the children it just completed instead of
        re-running the whole pass. None walks every group (the reconcile
        contract)."""
        for group_ids in self._identity_groups(variant_table):
            if only_person_ids is not None and not only_person_ids.intersection(
                group_ids
            ):
                continue
            while True:
                present = [pid for pid in group_ids if pid in self._people]
                if len(present) < 2:
                    break
                best: tuple[tuple[int, int, int], str, str] | None = None
                for index, first_id in enumerate(present):
                    for second_id in present[index + 1:]:
                        if not self._duplicate_merge_allowed(
                            first_id, second_id, present,
                            residual_same_statement_merge=residual_same_statement_merge,
                            day_level_birth_tolerance=day_level_birth_tolerance,
                            variant_table=variant_table,
                            same_content_duplicate_merge=same_content_duplicate_merge,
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
                if self._cross_year_day_month_spouse_pair(keeper_id, duplicate_id):
                    # Keep the losing year reviewable on the survivor: the
                    # statement store carries it as a non-winning claim (the
                    # merge moves it across), and this note says why the pair
                    # was collapsed. No stated value is named (INV-05).
                    keeper = self._people[keeper_id]
                    if _CROSS_YEAR_MERGE_NOTE not in keeper.notes:
                        keeper.notes.append(_CROSS_YEAR_MERGE_NOTE)
                self._merge_identity(
                    keeper_id, duplicate_id, "duplicate-identity", changes, logger,
                )

    def merge_duplicate_identities_for(
        self,
        variant_table: VariantTable,
        person_ids: Iterable[str],
        logger: logging.Logger | None = None,
        *,
        residual_same_statement_merge: bool = True,
        day_level_birth_tolerance: bool = True,
        same_content_duplicate_merge: bool = True,
    ) -> list[FamilyConsistencyChange]:
        """Re-ask the duplicate predicate over the name groups of
        ``person_ids`` (M094/S02 T03).

        The post-crawl register parent-pair completion runs AFTER
        ``reconcile_family_consistency`` (adding an edge during the walk would
        change lineage, see ``crawl._complete_register_parent_pairs``), so a
        death-register identity that stated the father cell alone is only
        evidence-equal to its birth identity once the completion has recorded
        the family's own mother. This entry point collapses exactly those
        pairs: the same conservative predicate and the same field rollbacks
        the consistency pass uses, restricted to the completed children's
        groups, never a new similarity measure (INV-02). Returns the changes
        so the caller can report them on the shared name-free ledger."""
        ids = frozenset(person_ids)
        changes: list[FamilyConsistencyChange] = []
        if not ids:
            return changes
        self._merge_duplicate_identities(
            variant_table, changes, logger or logging.getLogger(__name__),
            residual_same_statement_merge=residual_same_statement_merge,
            day_level_birth_tolerance=day_level_birth_tolerance,
            same_content_duplicate_merge=same_content_duplicate_merge,
            only_person_ids=ids,
        )
        return changes

    @staticmethod
    def _move_identity_statements(
        keeper: "Person", duplicate: "Person",
    ) -> tuple[int, int]:
        """Move every statement the duplicate holds onto the keeper and
        adopt the duplicate's winner for a field the keeper does not state
        (M065/S01, D195).

        Returns ``(appended, deduped)`` counts -- the name-free quantity the
        identity merge's DEBUG line reports.  A claim the keeper already
        holds (same ``(field, value, document)`` key) is deduped there, with
        the duplicate's matched evidence rows unioned into it; a claim only
        the duplicate held is appended with its document and evidence.  The
        keeper's incumbent pointer always wins: a field is re-pointed only
        when the keeper has no winner, and then at the keeper's own statement
        for the duplicate's winning claim (ids are per-person, so the
        duplicate's id is never transplanted).
        """
        appended = 0
        deduped = 0
        for statement in list(duplicate.statements.values()):
            key = (statement.field, statement.value, statement.document_url)
            existed = key in keeper.statements
            keeper._append_statement(
                statement.field,
                statement.value,
                document_url=statement.document_url,
                evidence=statement.evidence,
            )
            if existed:
                deduped += 1
            else:
                appended += 1
        for field_name in STATEMENT_FIELDS:
            if keeper.winner.get(field_name) is not None:
                continue
            duplicate_winner = duplicate.winner_statement(field_name)
            if duplicate_winner is None:
                continue
            adopted = keeper.statements.get(
                (
                    duplicate_winner.field,
                    duplicate_winner.value,
                    duplicate_winner.document_url,
                )
            )
            if adopted is not None:
                keeper._set_winner(field_name, adopted.statement_id)
        return appended, deduped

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
        withheld_spouse_ids: set[str] = set()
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
                if rel.type == "spouse":
                    # M077: a merge must never CREATE an impossible marriage.
                    # The duplicate may hold a wrong-generation spouse edge
                    # (the measured grandparent-derivation artifact); moving
                    # it onto the survivor would put a partner more than a
                    # generation away on the merged record. Withhold the edge
                    # and keep the person, exactly the INV-03 shape.
                    other_id = (
                        rel.person_b if rel.person_a == duplicate_id
                        else rel.person_a
                    )
                    spouse = self._people.get(other_id)
                    if (
                        other_id != keeper_id
                        and spouse is not None
                        and self._spouse_birth_gap_implausible(keeper, spouse)
                    ):
                        withheld_spouse_ids.add(other_id)
                        continue
            if new_a == new_b:
                continue
            if rel.type in ("spouse", "sibling"):
                new_a, new_b = _symmetric_endpoint_order(new_a, new_b)
            evidence = rel.evidence
            if evidence.candidate_person_id == duplicate_id:
                # The merged identity IS the endpoint the spouse candidate
                # resolved onto, so its row's stated reading now belongs to
                # the keeper (M060/S03). Without this re-point the post-crawl
                # spouse repair would skip the moved edge as unattributable.
                evidence = replace(evidence, candidate_person_id=keeper_id)
            moved_edges.append(Relationship(
                type=rel.type, person_a=new_a, person_b=new_b,
                confidence=rel.confidence, evidence=evidence,
                parent_statement=rel.parent_statement,
            ))

        # Move recorded marriages and their provenance onto the keeper.
        moved_marriages = False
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
            moved_marriages = True
            if key in self._marriage_provenance:
                provenance = self._marriage_provenance.pop(key)
                target = self._marriage_provenance.setdefault(new_key, {})
                for field_name, source in provenance.items():
                    target.setdefault(field_name, source)
        if moved_marriages:
            # M073/S02: the unions now name the keeper, so the marriage-year
            # projection keyed on the old endpoint is stale.
            self._marriage_version += 1

        # M081/S03: a deferred parent-child claim holds the same endpoint ids
        # the moved edges use, so it follows the merge the same way -- a
        # claim naming the survivor would otherwise be dropped with the
        # duplicate node.
        if self._deferred_parent_child_claims:
            self._deferred_parent_child_claims = [
                replace(
                    claim,
                    relationship=replace(
                        claim.relationship,
                        person_a=(
                            keeper_id
                            if claim.relationship.person_a == duplicate_id
                            else claim.relationship.person_a
                        ),
                        person_b=(
                            keeper_id
                            if claim.relationship.person_b == duplicate_id
                            else claim.relationship.person_b
                        ),
                    ),
                )
                if duplicate_id in (
                    claim.relationship.person_a, claim.relationship.person_b,
                )
                else claim
                for claim in self._deferred_parent_child_claims
            ]

        # M097/S05/T03: a withheld parent-child pair names the same endpoint
        # ids, so a merge must remap it too or the survivor loses the record
        # that its family evidence is incomplete.
        if self._withheld_parent_child_pairs:
            remapped_pairs: set[tuple[str, str]] = set()
            for parent_id, child_id in self._withheld_parent_child_pairs:
                new_parent = (
                    keeper_id if parent_id == duplicate_id else parent_id
                )
                new_child = (
                    keeper_id if child_id == duplicate_id else child_id
                )
                if new_parent != new_child:
                    remapped_pairs.add((new_parent, new_child))
            self._withheld_parent_child_pairs = remapped_pairs

        # Remove the duplicate's edges and node before re-adding moved edges,
        # so a new edge cannot be confused with one of its own old copies.
        self.g.remove_node(duplicate_id)
        if self._parent_child_graph.has_node(duplicate_id):
            self._parent_child_graph.remove_node(duplicate_id)

        # Move the duplicate's statements onto the keeper (M065/S01, D195):
        # every (field, value, document) claim the duplicate held is now a
        # claim the surviving identity holds, deduped on the same key with
        # the evidence tuple unioned, and each field the keeper did not
        # already supply adopts the duplicate's winner.  The keeper's
        # incumbent is decided first, so a value the keeper already states
        # is never displaced -- exactly the old first-set fill's value
        # semantics, but a value that LOST on the duplicate (a coarse date,
        # a conflicting place) moves across as a recorded claim instead of
        # vanishing with the node.
        appended, deduped = self._move_identity_statements(keeper, duplicate)
        if keeper.death_kind is None and duplicate.death_kind is not None:
            # death_kind is a plain field beside the derived death_context;
            # it copies first-set like before.
            keeper.death_kind = duplicate.death_kind
        if (
            keeper.death_origin_place is None
            and duplicate.death_origin_place is not None
        ):
            # M094/S01 T03: the death's stated origin is corroboration
            # provenance for the death facts that just moved, so it
            # follows them across the merge.
            keeper.death_origin_place = duplicate.death_origin_place
        logger.debug(
            "[statements] action=merge-identity person=%s appended=%d "
            "deduped=%d",
            keeper_id,
            appended,
            deduped,
        )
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
        # Anchor-index entries the merged duplicate owned now point at the
        # surviving identity (the same consolidation the name index gets
        # below). Partial identities are not part of the same-name merge
        # groups in practice, but a dangling anchor must never outlive the
        # node it names.
        for anchor, person_id in list(self._identity_anchor_index.items()):
            if person_id == duplicate_id:
                self._identity_anchor_index[anchor] = keeper_id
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
        # The composite-sibling index mirrors the name index; the merge above
        # can drop a composite key entirely (a survivor keeps one canonical
        # entry), so rebuild it from the consolidated index (M080/S01 T02).
        self._rebuild_composite_suffix_index()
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

        # M077: record the spouse edges the merge refused to move. INV-03: the
        # edge is withheld, both people stay, and both carry the reason.
        for other_id in sorted(withheld_spouse_ids, key=lambda pid: int(pid[1:])):
            other = self._people.get(other_id)
            if other is None:
                continue
            note = (
                "Spouse edge withheld when this identity absorbed a duplicate "
                "record: the recorded partner's stated birth year is more "
                "than a plausible generation away from this person's, so the "
                "pair cannot be one marriage -- verify against the source "
                "documents."
            )
            for recipient in (keeper, other):
                if note not in recipient.notes:
                    recipient.notes.append(note)
            self._record_consistency_change(
                changes, logger,
                action="withhold-spouse",
                reason="moved-generation-gap",
                person_id=keeper_id,
                related_ids=(other_id,),
                birth_year=keeper.birth_year,
                death_year=keeper.death_year,
            )

        self._record_consistency_change(
            changes, logger,
            action="merge-identity",
            reason=reason,
            person_id=keeper_id,
            related_ids=(duplicate_id,),
            birth_year=keeper.birth_year,
            death_year=keeper.death_year,
        )

    def _parent_child_document_urls(
        self, parent_id: str, child_id: str,
    ) -> set[str]:
        """The raw ``evidence.document_url`` values of every parent-child
        edge ``parent_id -> child_id``.

        Blank/missing URLs are normalized to ``""`` so the twin guard can
        treat one as a match (a document we cannot name is not a document we
        can prove different). Read-only: no version bump."""
        urls: set[str] = set()
        for _, data in self.g.get_edge_data(parent_id, child_id, default={}).items():
            rel: Relationship = data["rel"]
            if rel.type != "parent-child":
                continue
            urls.add(rel.evidence.document_url or "")
        return urls

    def _cross_document_same_row_allowed(
        self, a_id: str, b_id: str, variant_table: VariantTable,
    ) -> bool:
        """Are these two identities two transcriptions of ONE family-sheet
        row? The full predicate of sub-pass 7; every clause must hold.

        No similarity measure participates (INV-02): the given names must
        DIFFER under ``person_identity_key`` (so the name machinery could
        never fold the pair and is not asked to), while everything else is
        an exact structural statement -- the same fully-dated birth, the same
        recorded parent set, shared children, no direct edge. The twin guard
        is the last clause: for every shared parent the parent-child edges to
        the two identities must name DISJOINT documents, because a single
        document listing both is the positive statement of two people (twins
        or merely two same-dated siblings), and an unnamed document cannot be
        shown to be a different one."""
        if a_id == b_id:
            return False
        a, b = self._people.get(a_id), self._people.get(b_id)
        if a is None or b is None:
            return False
        key_a = person_identity_key(
            normalize_display_casing(a.primary_given),
            normalize_display_casing(a.primary_surname),
            variant_table,
        )
        key_b = person_identity_key(
            normalize_display_casing(b.primary_given),
            normalize_display_casing(b.primary_surname),
            variant_table,
        )
        if not (key_a.is_matchable and key_b.is_matchable):
            return False
        if key_a.surname != key_b.surname:
            return False
        if key_a.given == key_b.given:
            # Same identity key is sub-pass 4's job, never this one.
            return False

        # A full date is required on BOTH sides. A year-only (or month-only)
        # date is the twin-ambiguous shape: same-named children born the same
        # year are an ordinary family, not two transcriptions of one row.
        date_a = parse_date(a.birth_year) if a.birth_year else None
        date_b = parse_date(b.birth_year) if b.birth_year else None
        if date_a is None or date_b is None:
            return False
        for component in ("year", "month", "day"):
            left = getattr(date_a, component)
            right = getattr(date_b, component)
            if left is None or right is None or left != right:
                return False

        if a.birth_place and b.birth_place:
            if normalize_place(a.birth_place) != normalize_place(b.birth_place):
                return False
        if not self._death_data_compatible(a_id, b_id):
            return False
        if a.sex and b.sex and a.sex != b.sex:
            return False

        # A direct edge is positive evidence of two people.
        if self.relation_types_between(a_id, b_id):
            return False

        parents_a = self._recorded_parents(a_id)
        parents_b = self._recorded_parents(b_id)
        if not parents_a or parents_a != parents_b:
            return False

        # The parent-child view, never sibling edges (a sibling edge is
        # optional and a missing one proves nothing): at least two OTHER
        # children of the shared parents. Two co-children make the shared
        # row a family rather than an incidental pair of names.
        co_children: set[str] = set()
        for parent_id in parents_a:
            co_children.update(self.children_of(parent_id))
        co_children -= {a_id, b_id}
        if len(co_children) < 2:
            return False

        # Twin guard: one document asserting both is two people.
        for parent_id in parents_a:
            urls_a = self._parent_child_document_urls(parent_id, a_id)
            urls_b = self._parent_child_document_urls(parent_id, b_id)
            if not urls_a or not urls_b:
                return False
            if "" in urls_a or "" in urls_b:
                return False
            if urls_a & urls_b:
                return False
        return True

    def _merge_cross_document_same_rows(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Merge two differently-named identities that are two transcriptions
        of the same family-sheet row (M057/S02, sub-pass 7).

        The measured shape: two source families transcribe one row and
        disagree on a middle name (same parents, same full birth date, same
        siblings). The name key can never fold them and INV-02 forbids any
        string-similarity guess, so the only honest evidence is structural --
        one family row, two documents, no document asserting both.

        Candidates are persons with a FULLY dated birth (year, month AND day)
        and a non-empty recorded parent set, grouped by (canonical surname,
        recorded parent set, parsed birth date). A pair inside a group is
        considered only when every clause of
        :meth:`_cross_document_same_row_allowed` holds -- differing given
        keys, equal full dates, compatible place/death/sex data, identical
        parent set, at least two other shared children, no direct edge, and
        the twin guard (the two identities' parent-child edge documents are
        disjoint for every shared parent; a blank URL counts as a match).

        The survivor is chosen by the same keeper scoring the duplicate merge
        uses (fact count, then edge count, then the lower id) and merged via
        :meth:`_merge_identity`, which moves the edges/provenance, keeps
        exactly one identity-index key and bumps both version counters. A
        reviewer note naming the two spellings is appended to the keeper
        BEFORE the merge so it survives on the survivor. Idempotent: after the
        merge only one such node remains, so a second call finds nothing.

        Cost: bucketing is one O(people) walk; each merge then costs what
        :meth:`_merge_identity` costs -- one relationship scan plus one
        identity-index scan -- so M merges are O(M * (edges + index keys)).
        That is quadratic only in a degenerate corpus where hundreds of rows
        each carry a second transcription (measured: 5,000 people / 1,000
        merges ~17s); the measured 4,691-row export fires 3 merges, and the
        S01 census reports the candidate and refusal counts before that cost
        can go unnoticed."""
        groups: dict[tuple[str, tuple[str, ...], tuple[int, int, int]], list[str]] = {}
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            person = self._people[person_id]
            birth = parse_date(person.birth_year) if person.birth_year else None
            if (
                birth is None
                or birth.year is None
                or birth.month is None
                or birth.day is None
            ):
                continue
            parents = self._recorded_parents(person_id)
            if not parents:
                continue
            key = person_identity_key(
                normalize_display_casing(person.primary_given),
                normalize_display_casing(person.primary_surname),
                variant_table,
            )
            if not key.is_matchable:
                continue
            group_key = (
                key.surname,
                tuple(sorted(parents, key=lambda pid: int(pid[1:]))),
                (birth.year, birth.month, birth.day),
            )
            groups.setdefault(group_key, []).append(person_id)

        for group_key in sorted(groups):
            while True:
                present = [pid for pid in groups[group_key] if pid in self._people]
                if len(present) < 2:
                    break
                best: tuple[tuple[int, int, int], str, str] | None = None
                for index, first_id in enumerate(present):
                    for second_id in present[index + 1:]:
                        if not self._cross_document_same_row_allowed(
                            first_id, second_id, variant_table,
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
                keeper = self._people[keeper_id]
                duplicate = self._people[duplicate_id]
                note = (
                    "Identity merged with another transcription of the same "
                    "family row whose given name differs "
                    f"('{keeper.primary_given}' vs '{duplicate.primary_given}')"
                    " -- verify this merge is correct."
                )
                if note not in keeper.notes:
                    keeper.notes.append(note)
                self._merge_identity(
                    keeper_id, duplicate_id, "cross-document-row",
                    changes, logger,
                )

    def _reassign_mismatched_spouse_edges(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Move a spouse edge onto the same-named identity its own source
        row states, when the endpoint it was resolved onto now contradicts
        that row (M060/S03).

        A spouse edge built from a candidate mention records the candidate's
        OWN stated birth data on its Evidence (``candidate_person_id`` plus
        ``candidate_birth_year``/``_place``; D074 record-context data is
        deliberately never stamped). The row may have been resolved before a
        later document split the same-name group further, leaving the edge on
        an identity the row's data contradicts -- the measured shape is a
        grandparent-sheet spouse attached to a same-named default while the
        row belongs to another, later-created identity. The crawl's own
        endpoint gate cannot repair an edge that is already in the graph, and
        identity decisions must stay exact (INV-02), so this pass re-decides
        only from the edge's own recorded statement:

        - the endpoint the candidate resolved onto must CONFLICT with the
          candidate's stated data under ``_describe_conflict`` -- the same
          predicate ``merge_person_attrs`` and the crawl's endpoint guard
          use. A missing side is never a conflict, and a within-tolerance
          year difference is source noise, not a mismatch;
        - exactly one same-named identity must POSITIVELY AGREE with the
          stated data (``_fact_positively_agrees_with_variant``: at least one
          stated datum equal under the machinery's own comparisons, none
          contradicting). Zero agreeing identities leave nowhere to move; two
          or more would be a guess between real people. In both cases the
          edge is withheld with an INV-03 note and both Person nodes stay.

        A move carries the edge's Evidence (document, snippet, pattern and
        the candidate's stated reading) unchanged except for the re-pointed
        ``candidate_person_id``, and moves the recorded marriage/provenance
        when removing the edge strands the old pair. A withheld edge leaves
        any recorded marriage in place: the review surface still shows the
        rejected union, while GEDCOM families (derived from edges) no longer
        contain it. Idempotent: a moved edge's endpoint now agrees with its
        own stated data, and a withheld edge is gone, so a second call finds
        nothing left to do."""
        groups = self._identity_key_groups(variant_table)
        for a_id, b_id, edge_key, data in list(self.g.edges(keys=True, data=True)):
            rel: Relationship = data["rel"]
            if rel.type != "spouse" or a_id == b_id:
                continue
            evidence = rel.evidence
            stated_year = evidence.candidate_birth_year
            stated_place = evidence.candidate_birth_place
            candidate_id = evidence.candidate_person_id
            if not candidate_id or (not stated_year and not stated_place):
                continue
            person = self._people.get(candidate_id)
            if person is None:
                continue
            if candidate_id == a_id:
                other_id = b_id
            elif candidate_id == b_id:
                other_id = a_id
            else:
                # The recorded endpoint is no longer on this edge (a defensive
                # divergence; every mutation path keeps it in step). Without a
                # known endpoint the pass must not guess which side to move.
                continue
            other_person = self._people.get(other_id)
            if other_person is None:
                continue

            contradicts = any(
                _describe_conflict(field_name, getattr(person, field_name), stated)
                for field_name, stated in (
                    ("birth_year", stated_year),
                    ("birth_place", stated_place),
                )
                if stated and getattr(person, field_name)
            )
            if not contradicts:
                continue

            # The same-name group is precomputed once for the whole pass: the
            # candidate's own name is the current endpoint's canonical key
            # (the row resolved here), so a dict lookup replaces a full
            # person scan per edge -- keeping the pass O(people + edges).
            name_key = person_identity_key(
                normalize_display_casing(person.primary_given),
                normalize_display_casing(person.primary_surname),
                variant_table,
            )
            agreeing = [
                alt_id
                for alt_id in groups.get((name_key.given, name_key.surname), [])
                if alt_id != candidate_id
                and alt_id != other_id
                and _fact_positively_agrees_with_variant(
                    self._people[alt_id], stated_year, stated_place,
                )
            ]
            if len(agreeing) == 1:
                target_id = agreeing[0]
                self.g.remove_edge(a_id, b_id, key=edge_key)
                # add_relationship bumps the topology counter too, but it may
                # return early on a duplicate-evidence edge, and the removal
                # above already changed topology (D085).
                self._topology_version += 1
                new_a, new_b = _symmetric_endpoint_order(other_id, target_id)
                self.add_relationship(Relationship(
                    type="spouse",
                    person_a=new_a,
                    person_b=new_b,
                    confidence=rel.confidence,
                    evidence=replace(evidence, candidate_person_id=target_id),
                ))
                self._move_stranded_marriage(candidate_id, other_id, target_id)
                self._record_consistency_change(
                    changes, logger,
                    action="reassign-spouse",
                    reason="candidate-birth-data",
                    person_id=target_id,
                    related_ids=(candidate_id, other_id),
                    birth_year=stated_year,
                )
                continue

            clause = (
                "more than one same-named identity agrees with it"
                if agreeing
                else "no same-named identity agrees with it"
            )
            stated = ", ".join(
                part for part in (
                    f"birth year {stated_year!r}" if stated_year else "",
                    f"birth place {stated_place!r}" if stated_place else "",
                ) if part
            )
            reason = (
                "ambiguous-candidate-identity" if agreeing
                else "no-agreeing-identity"
            )
            self.g.remove_edge(a_id, b_id, key=edge_key)
            self._topology_version += 1
            # INV-03 shape: the edge is rejected, both Person nodes stay, and
            # each carries a reviewable note naming the other endpoint. The
            # stated data always describes the CANDIDATE endpoint (the row's
            # own mention), never the partner -- the reason must say so.
            lead = "Family consistency pass withheld the spouse edge to "
            detail = (
                f"the source row states {stated} for {person.display_name()}, "
                f"which conflicts with {{subject}} and {clause} "
                "-- verify against the source documents."
            )
            person_note = lead + other_person.display_name() + ": " + detail.format(
                subject="this identity",
            )
            other_note = lead + person.display_name() + ": " + detail.format(
                subject="that identity",
            )
            for recipient, note in (
                (person, person_note),
                (other_person, other_note),
            ):
                if note not in recipient.notes:
                    recipient.notes.append(note)
            self._record_consistency_change(
                changes, logger,
                action="withhold-spouse",
                reason=reason,
                person_id=candidate_id,
                related_ids=(other_id,),
                birth_year=stated_year,
            )

    def _parent_cell_name_key(
        self, parent_id: str, child_id: str, variant_table: VariantTable,
    ) -> tuple[str, str] | None:
        """The INV-02 name key of one recorded parent cell (M076/S01).

        The row's own ``ParentStatement`` names the cell when it is complete
        (the statement is the record's claim about this cell, never a node's
        later-merged data). A statement-less edge falls back to the parent
        node's canonical name, and an unmatchable parent (D-08) yields None
        so that cell is simply not comparable -- absence of evidence, never a
        fabricated cell."""
        statement = self._parent_child_graph.edges[
            parent_id, child_id
        ].get("parent_statement")
        if statement is not None:
            return (statement.given, statement.surname)
        parent = self._people.get(parent_id)
        if parent is None:
            return None
        key = person_identity_key(
            normalize_display_casing(parent.primary_given),
            normalize_display_casing(parent.primary_surname),
            variant_table,
        )
        if not key.is_matchable:
            return None
        return (key.given, key.surname)

    def _parent_edges_by_cell(
        self, child_id: str, variant_table: VariantTable,
    ) -> dict[tuple[str, str], tuple[str, Relationship]]:
        """One representative parent edge per recorded parent CELL.

        Keyed by the cell's ``(given, surname)`` name key, so two duplicate
        parent nodes carrying one name are one cell (exactly the census's
        parent-set comparison, INV-02). The stored edge is the most recently
        recorded one for that cell -- the same edge whose statement the
        parent-child view carries -- so its evidence and row statement are
        what a re-derivation copies."""
        cells: dict[tuple[str, str], tuple[str, Relationship]] = {}
        if not self._parent_child_graph.has_node(child_id):
            return cells
        for parent_id in sorted(
            self._parent_child_graph.predecessors(child_id),
            key=lambda pid: int(pid[1:]),
        ):
            cell = self._parent_cell_name_key(parent_id, child_id, variant_table)
            if cell is None:
                continue
            edges = self._parent_child_relationships(parent_id, child_id)
            if not edges:
                continue
            cells[cell] = (parent_id, edges[-1])
        return cells

    def _parent_child_relationships(
        self, parent_id: str, child_id: str,
    ) -> list[Relationship]:
        """The parent-child ``Relationship`` rows recorded for one pair, in
        insertion order (the MultiDiGraph keeps every independent source)."""
        return [
            data["rel"]
            for data in self.g.get_edge_data(parent_id, child_id, default={}).values()
            if data["rel"].type == "parent-child"
        ]

    def _shares_a_recorded_spouse(self, first_id: str, second_id: str) -> bool:
        """Do these two nodes record the SAME spouse person (M076/S01)?

        Compared on the spouse's content stable id, not the node id: a spouse
        recorded from two documents can sit on two duplicate nodes that are
        one person, and the re-derivation's gate is "same spouse", not "same
        row". A pair with no spouse on either side shares nothing."""
        first_spouses = {
            self.person_stable_id(self._people[pid])
            for pid in self.spouses_of(first_id)
            if pid in self._people
        }
        second_spouses = {
            self.person_stable_id(self._people[pid])
            for pid in self.spouses_of(second_id)
            if pid in self._people
        }
        return bool(first_spouses & second_spouses)

    def _rederive_missing_parent_edges(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Re-derive a dropped parent edge from a same-stable_id sibling node
        (M076/S01, docs/open_tasks.md section 87 "missing-parent").

        The measured shape: the duplicate-`stable_id` census surfaces one
        person as two nodes with the same content stable id (same name, birth
        and death) and the same recorded spouse, but one node carries a
        father and a mother cell while the other's father-or-mother cell is
        empty. That empty cell is a parent edge DROPPED on the split-off
        node, not a parent disagreement: INV-02's deliberate different-parent
        split (the 8 clusters this pass must not touch) requires both nodes to
        STATE a parent and for the stated parents to differ. A cell one node
        never states is missing data, so copying the sibling node's edge is
        re-derivation, not a merge guess.

        Only when the pair shares a content stable id (same name, birth and
        death), shares a recorded spouse person, has no direct edge between
        the two nodes (a direct edge is positive evidence of two people), has
        a NON-EMPTY partial parent set, and that set is a STRICT name-key
        subset of the fuller node's cells is the missing cell copied. The
        merge predicate's own deliberate-split guards are reused, never
        relaxed: the concurrent-union marker, the fused-spouse marker and a
        family that postdates a stated death all keep the pair apart, and a
        recorded sex conflict is the same direct evidence of two people. A
        node with no parent data at all is left alone (nothing proves a
        dropped edge rather than a genuinely parentless row), and a
        differently stated parent is left alone (the different-parent
        bucket). The copy carries the fuller edge's evidence and
        ``parent_statement`` unchanged -- the same document states this
        person's parent, and the two nodes are one content identity.

        The pass runs before the merge re-run, so the now parent-set-equal
        pair collapses through the ordinary duplicate merge. Idempotent: after
        the copy the two cell sets are equal, so a second call finds no strict
        subset left.

        Cost: one O(people) grouping walk plus, inside each same-stable_id
        group, an O(pairs) scan whose parent-cell read is O(parents) per node
        (at most two) -- bounded by the duplicate-group size, exactly like the
        duplicate merge itself."""
        groups: dict[str, list[str]] = {}
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            stable_id = self.person_stable_id(self._people[person_id])
            groups.setdefault(stable_id, []).append(person_id)

        for stable_id in sorted(groups):
            members = groups[stable_id]
            if len(members) < 2:
                continue
            for index, first_id in enumerate(members):
                for second_id in members[index + 1:]:
                    self._rederive_pair_missing_parents(
                        first_id, second_id, variant_table, changes, logger,
                    )

    def _rederive_pair_missing_parents(
        self, first_id: str, second_id: str, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Apply the M076/S01 guards to one same-stable_id pair and copy the
        missing cell's edge when every guard holds.

        The guards are the conservative ones the duplicate merge already
        uses for "these are two people" -- a direct edge, the concurrent-union
        and fused-spouse markers, a family that postdates a stated death, and
        a recorded sex conflict -- plus this pass's own shared-spouse,
        strict-subset shape. Re-deriving only where the pair is otherwise
        merge-eligible means the copied edge is never stranded on a pair the
        merge deliberately keeps apart."""
        if first_id not in self._people or second_id not in self._people:
            return
        if first_id == second_id:
            return
        # A direct edge is positive evidence of two people (INV-03 shape).
        if self.relation_types_between(first_id, second_id):
            return
        # The deliberate-split markers are the pair's own positive evidence
        # for TWO people: the concurrent-union split and the fused-spouse
        # split created these nodes on purpose, so copying a parent across
        # them would put one man's family back on a node the split exists to
        # keep apart. Reusing the merge predicate's own guards (never a new
        # heuristic) keeps this pass from acting where the merge re-run would
        # refuse and leave the copied edge stranded on a deliberate split.
        if self._holds_concurrent_union_evidence(first_id, second_id):
            return
        if self._holds_fused_spouse_evidence(first_id, second_id):
            return
        if self._family_postdates_stated_death(first_id, second_id):
            return
        first_person = self._people[first_id]
        second_person = self._people[second_id]
        # A recorded, differing sex is a direct statement that these are two
        # people, so a missing cell is missing data, not a dropped edge.
        # Only a conflict (both stated and different) blocks; an unstated sex
        # is not evidence either way (INV-02: never guess from absence).
        if (
            first_person.sex is not None
            and second_person.sex is not None
            and first_person.sex != second_person.sex
        ):
            return
        if not self._shares_a_recorded_spouse(first_id, second_id):
            return
        first_cells = self._parent_edges_by_cell(first_id, variant_table)
        second_cells = self._parent_edges_by_cell(second_id, variant_table)
        if len(first_cells) >= len(second_cells):
            full_id, full_cells = first_id, first_cells
            partial_id, partial_cells = second_id, second_cells
        else:
            full_id, full_cells = second_id, second_cells
            partial_id, partial_cells = first_id, first_cells
        # Only the "one cell empty, the other stated" shape: the partial node
        # must already have a parent (a parentless node is not a dropped edge)
        # and its cells must be a STRICT subset (a differently stated parent
        # is the different-parent bucket and must stay untouched).
        if not partial_cells:
            return
        if not set(partial_cells) < set(full_cells):
            return
        if len(full_cells) - len(partial_cells) != 1:
            return
        partial = self._people[partial_id]
        for cell in sorted(set(full_cells) - set(partial_cells)):
            parent_id, source_rel = full_cells[cell]
            # The parent-child view's own statement is the authoritative one
            # (M068/S02): the copied cell must be COMPLETE exactly as the
            # full node recorded it, never a bare edge the identity guard
            # would later read as "incomplete".
            statement = source_rel.parent_statement
            if (
                statement is None
                and self._parent_child_graph.has_edge(parent_id, full_id)
            ):
                statement = self._parent_child_graph.edges[
                    parent_id, full_id
                ].get("parent_statement")
            # ``add_relationship`` is a no-op when this exact evidence is
            # already recorded; only a real topology change is a
            # re-derivation worth noting or logging.
            before_topology = self._topology_version
            self.add_relationship(Relationship(
                type="parent-child",
                person_a=parent_id,
                person_b=partial_id,
                confidence=source_rel.confidence,
                evidence=source_rel.evidence,
                parent_statement=statement,
            ))
            if self._topology_version == before_topology:
                continue
            note = (
                "Parent edge re-derived from another node for this same "
                "person (same stable identity, birth and recorded spouse): "
                "one parent cell was empty on this node and the sibling node "
                "states the missing parent -- verify against the source "
                "documents."
            )
            if note not in partial.notes:
                partial.notes.append(note)
            self._record_consistency_change(
                changes, logger,
                action="rederive-parent",
                reason="missing-parent-cell",
                person_id=partial_id,
                related_ids=(full_id, parent_id),
                birth_year=partial.birth_year,
                death_year=partial.death_year,
            )

    def _stated_cell_sexes(self, parent_id: str) -> dict[str, set[str]]:
        """The parent CELL roles one parent node was recorded in, by sex.

        A parent cell's role IS the sex its labelled column states
        (``parent_sex``: ``M`` from a Father column / ``husband:`` /
        ``father:`` row, ``F`` from a Mother column / ``wife:`` /
        ``mother:`` row, never guessed from the name -- D-14), and sex is a
        statement-backed field, so every cell the sources placed this name
        in survives as a statement even when the merge kept only one as the
        winner. Keyed by the stated value, holding the distinct document
        URLs that state it; a source-less statement (empty URL) states no
        document and is dropped, because it cannot corroborate a cell.

        Only the two labelled values participate: anything else is not a
        cell role this machinery ever records."""
        person = self._people.get(parent_id)
        if person is None:
            return {}
        stated: dict[str, set[str]] = {}
        for statement in person.statements_for("sex"):
            value = statement.value
            if value not in ("M", "F") or not statement.document_url:
                continue
            stated.setdefault(value, set()).add(statement.document_url)
        return stated

    def _cell_sex_corroboration(
        self, parent_id: str, co_parent_ids: tuple[str, ...], sex: str,
    ) -> int:
        """How many documents state this parent's cell role as ``sex`` *and*
        place a co-parent of the same child in the COMPLEMENTARY cell.

        That is the sibling node's testimony as the graph can read it: the
        record that names this parent in one cell and the other parent in
        the opposite cell states a complete, internally consistent couple,
        so its reading of this name's cell is the one the source supports. A
        document that names only the one cell -- the shifted row -- states no
        companion and therefore corroborates nothing. The count is of
        DISTINCT documents, so one document repeated is one claim, and a
        document that ALSO states the complementary value for this same
        parent is excluded: it names this name in both cells (for some
        child), so it cannot say which cell is the right one."""
        complementary = "F" if sex == "M" else "M"
        stated = self._stated_cell_sexes(parent_id)
        documents = stated.get(sex, set()) - stated.get(complementary, set())
        if not documents:
            return 0
        corroborating: set[str] = set()
        for co_parent_id in co_parent_ids:
            partner_docs = self._stated_cell_sexes(co_parent_id).get(
                complementary, set()
            )
            corroborating |= documents & partner_docs
        return len(corroborating)

    def _reattribute_shifted_parent_cells(
        self,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Move a shifted parent name to its correct cell (M076/S02,
        docs/open_tasks.md section 87 "cell-shift").

        The measured shape: one person's records put a parent name in the
        wrong cell -- the mother's name in the father cell (so the export's
        father column names her and the mother column is empty or holds the
        father's name), or the father's name in the mother cell. A cell's
        role is the sex its labelled column states and sex is stored as a
        statement, so a shifted cell leaves the parent node holding BOTH
        sex values: the shifted document's ``M`` (or ``F``) and the correct
        document's complement. Only the merge winner decides the exported
        slot (``families()`` assigns HUSB/WIFE from the winning sex), and
        the winner is whichever document arrived first -- an accident of
        crawl order, not evidence.

        The tie-break is the source's own testimony, never the name text:
        a document that states this parent's cell role as ``M`` *and* places
        a co-parent of the same child in the complementary ``F`` cell names
        a complete couple, so its reading is self-consistent. A document
        that names only the one cell (the shifted row) has no companion and
        corroborates nothing. Only when exactly one of the two stated values
        has such corroboration and the other has none is the winner moved to
        the corroborated value -- that re-attributes the name to its correct
        cell (``families()`` then puts a mother in the WIFE slot, a father in
        the HUSB slot) without adding, removing or re-pointing any edge.

        Both directions are the same shape, so one pass covers
        mother-in-father-cell and father-in-mother-cell. Nothing is guessed:
        the pass never compares names for similarity (INV-02), never changes
        which person a child is linked to, never adds a parent edge, and
        never drops a person or an edge. Ambiguity is silence, not a guess:
        contradictory testimony on both sides (each cell corroborated, or
        neither), a parent with only one stated cell role, a child without
        both recorded parents (no couple to be consistent with), and a
        value that already wins all leave the node exactly as the crawl
        resolved it -- so the different-parent bucket is untouched, because
        a genuinely different parent name has no complementary co-parent
        statement behind its cell. Idempotent: after the move the
        corroborated value already wins, so a second call records nothing.

        CONDITIONAL (``reattribute_shifted_parent_cells``): skipped entirely
        when the field rollback is off, so the winner stays whichever cell
        the crawl happened to record first."""
        for child_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if child_id not in self._people:
                continue
            parents = self.parents_of(child_id)
            # A cell can only be compared against the opposite cell when the
            # child records both parents: one recorded cell is the ordinary
            # missing-data shape (sub-pass 5b's job), never a shift.
            if len(parents) != 2:
                continue
            for parent_id in parents:
                parent = self._people[parent_id]
                stated = self._stated_cell_sexes(parent_id)
                if set(stated) != {"M", "F"}:
                    continue
                co_parent_ids = tuple(
                    pid for pid in parents if pid != parent_id
                )
                support = {
                    sex: self._cell_sex_corroboration(
                        parent_id, co_parent_ids, sex,
                    )
                    for sex in ("M", "F")
                }
                if bool(support["M"]) == bool(support["F"]):
                    # Both cells corroborated (two records disagree about
                    # the same couple) or neither (no complete pair anywhere)
                    # -- there is no source testimony to re-attribute from.
                    continue
                correct = "F" if support["F"] else "M"
                if parent.sex == correct:
                    # Already re-attributed (or the winner was never wrong):
                    # nothing to change, so a re-run records nothing.
                    continue
                statement = next(
                    (
                        candidate
                        for candidate in parent.statements_for("sex")
                        if candidate.value == correct
                        and candidate.document_url
                    ),
                    None,
                )
                if statement is None:
                    continue
                parent._set_winner("sex", statement.statement_id)
                note = (
                    "Parent cell re-attributed from another document for "
                    "this same child: this name was recorded in the "
                    f"{'mother' if correct == 'M' else 'father'} cell while "
                    "the record stating the complete parent pair places it "
                    f"in the {'father' if correct == 'M' else 'mother'} cell "
                    "-- verify against the source documents."
                )
                if note not in parent.notes:
                    parent.notes.append(note)
                self._record_consistency_change(
                    changes, logger,
                    action="reattribute-parent",
                    reason="shifted-parent-cell",
                    person_id=parent_id,
                    related_ids=(child_id, *co_parent_ids),
                    birth_year=parent.birth_year,
                    death_year=parent.death_year,
                )

    def _move_stranded_marriage(
        self, old_id: str, partner_id: str, new_id: str,
    ) -> None:
        """Move the recorded marriage of ``old_id``/``partner_id`` onto
        ``new_id``/``partner_id`` when the just-removed spouse edge was the
        old pair's last one.

        The marriage record is provenance of the union, not of the edge, so a
        moved endpoint must not leave it keyed to a pair that no longer has a
        spouse edge. When the old pair still carries another spouse edge the
        record stays with it; when the new pair already records a marriage the
        two are merged first-set, exactly like ``_merge_identity``."""
        old_key = frozenset({old_id, partner_id})
        if old_key not in self._marriages:
            return
        still_linked = any(
            data["rel"].type == "spouse"
            for data in self.g.get_edge_data(old_id, partner_id, default={}).values()
        )
        if still_linked:
            return
        new_key = frozenset({new_id, partner_id})
        year, place = self._marriages.pop(old_key)
        existing_year, existing_place = self._marriages.get(new_key, (None, None))
        self._marriages[new_key] = (existing_year or year, existing_place or place)
        # M073/S02: the union's person key set moved; the year projection
        # must not keep naming the old endpoint.
        self._marriage_version += 1
        provenance = self._marriage_provenance.pop(old_key, {})
        if provenance:
            target = self._marriage_provenance.setdefault(new_key, {})
            for field_name, source in provenance.items():
                target.setdefault(field_name, source)

    def _reattach_death_before_family_edges(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Move a family off a death-correct identity onto the adult the
        source records it belongs to (M060/S06).

        The measured shape: an infant's birth-and-death row and an adult's
        marriage/child rows resolve onto ONE identity because the name is the
        same, so the infant holds a marriage recorded 27 years after it died
        while a same-named adult fragment holds the rest of the children.
        ``_withhold_impossible_parent_child_edges`` rejects each impossible
        child edge but leaves the person holding them, and the withheld
        children are never attached to the adult -- the family is destroyed
        rather than moved.

        A person is a candidate when they state a birth and a death that put
        them UNDER the minimum marriage age at death (``sanity``'s 12-year
        floor) and EVERY dated family event that can plausibly be theirs (each
        spouse's recorded marriage year, each child's stated birth year, minus
        the events their own birth makes impossible -- see
        ``_plausible_family_event_years``) falls more than one year after the
        death -- the same one-year posthumous allowance ``sanity`` applies.
        All three halves are load-bearing. The age half is what separates this
        shape from an adult with a stale or borrowed death and one late child:
        that person was old enough to have some of the family, so their late
        edge belongs to the chronological withhold pass. A person who died as a
        child can have had no family at all, so the whole recorded family is
        someone else's. The "all" half keeps the pass off a family with any
        plausible pre-death event, where moving it would corrupt a real
        parent's family; the plausibility filter is what keeps one impossible
        edge (the measured b.1799 child of an 1848 infant) from masking the
        family the death does contradict. Missing dates are silence: no birth
        year or no dated family event is never evidence of this shape.

        The adult is then identified from the machinery's own vocabulary, in
        this order, and only when exactly one identity matches that tier:

        1. the source's own family rows -- the identity is the recorded spouse
           of the same marriage partner, or a recorded parent of one of the
           children;
        2. identical stated birth data (``_birth_data_positively_agrees``);
        3. the same family unit, stated by the source -- the identity's own
           recorded family overlaps this one (a shared child, a shared partner
           or a child stated as a sibling of one of these children), so the two
           fragments are one person's family;
        4. a placeholder: the identity states no vital facts at all and holds
           no family of its own, so nothing about it can conflict and moving
           the family onto it invents no fact. Preferred over minting yet
           another identity; two or more such placeholders are a guess and
           are refused.

        Two or more identities matching a tier is an ambiguity: every edge of
        the family is withheld with an INV-03 note on both sides (the family
        is rejected as evidence, no person is dropped). With no candidate at
        all, a distinct same-name identity is minted with no death and the
        family moves onto it -- the plan's conservative fallback, and the same
        choice INV-02 makes everywhere else: a duplicate a human can merge
        beats a wrong merge. The death-correct person keeps birth, death,
        parents and siblings only.

        Only the edges and the recorded marriage move; the Person's facts,
        provenance and notes stay where the source put them. Idempotent: the
        moved person has no family left (so it is no longer a candidate), the
        receiving adult can never itself be a candidate (it states no death,
        or a death that follows the family it now holds), and the
        duplicate-merge guard refuses to re-fuse the pair."""
        group_of: dict[str, tuple[str, str]] = {}
        groups = self._identity_key_groups(variant_table)
        for key, ids in groups.items():
            for pid in ids:
                group_of[pid] = key
        # The family index is built once and shared by every per-person check
        # in this pass (see _family_index): the scan is O(edges) once instead
        # of O(edges) per person. A move only ever ADDS family to a receiving
        # adult that never states a child death, so the snapshot stays sound
        # for every later candidate.
        spouses_by, children_by, _parents_by = self._family_index()
        # Explicit sibling edges (the source's own row linking two children of
        # one couple) are the one family link that survives when the father
        # edge was refused: tier 4 of the target search reads them, so the
        # pass builds the map once here instead of rescanning per candidate.
        siblings_by: dict[str, set[str]] = {}
        for rel in self.relationships():
            if rel.type != "sibling":
                continue
            siblings_by.setdefault(rel.person_a, set()).add(rel.person_b)
            siblings_by.setdefault(rel.person_b, set()).add(rel.person_a)
        # Every recorded union names both of its participants, whether or not
        # the per-document gate kept the spouse edge (the measured 1848 shape:
        # the marriage row records the pair, the edge was refused). The family
        # this pass moves is the one the source states, so the recorded pair is
        # part of it and the partner is a partner for corroboration too.
        recorded_partners: dict[str, set[str]] = {}
        for key in self._marriages:
            ids = sorted(key)
            for endpoint in ids:
                recorded_partners.setdefault(endpoint, set()).update(
                    other for other in ids if other != endpoint
                )

        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if person_id not in self._people:
                continue
            person = self._people[person_id]
            death = parse_date(person.death_year)
            if death is None:
                continue
            birth_year = _extract_year(person.birth_year)
            if birth_year is None:
                # Without the person's own birth the death alone cannot say
                # whether they were ever old enough to have this family.
                continue
            spouses = sorted(
                set(spouses_by.get(person_id, ()))
                | recorded_partners.get(person_id, set())
            )
            children = list(children_by.get(person_id, ()))
            if not spouses and not children:
                continue
            # Only the events that can be this person's own. A dated edge
            # their stated birth makes impossible (the measured b.1799 child
            # of an 1848 infant) is already rejected by the chronological
            # withhold pass, so it is not evidence that part of the family is
            # genuinely theirs -- letting one shield the whole family is how
            # the measured 1848 pair escaped this pass beside its 1875
            # marriage. The move itself leaves such an edge where it is, for
            # that withhold pass to reject.
            dated = self._plausible_family_event_years(person_id, birth_year)
            if not dated:
                continue
            earliest_event = min(dated)
            latest_event = max(dated)
            if earliest_event <= death.year + 1:
                # Some of this family fits before the death, so at least part
                # of it may genuinely be this person's; not this shape.
                continue
            movable_children = [
                child_id for child_id in children
                if (
                    (child_birth := _extract_year(
                        self._people[child_id].birth_year))
                    is None
                    or child_birth >= birth_year + MIN_PARENT_CHILD_GAP_YEARS
                )
            ]
            if not spouses and not movable_children:
                continue
            if death.year - birth_year >= MIN_MARRIAGE_AGE_YEARS:
                # They died as an adult, so some of the family may really be
                # theirs; a late child edge here is the ordinary
                # parent-death-before-child-birth case the withhold pass
                # already owns, not a whole family on the wrong person.
                continue

            key = group_of.get(person_id)
            if key is None:
                # A name missing one of its two parts is not an identity the
                # engine can match on (D-08), so there is no adult to identify
                # and minting another half-name would only add noise.
                continue
            same_named = [pid for pid in groups.get(key, []) if pid != person_id]
            admissible = [
                pid for pid in same_named
                if self._death_before_family_target_admissible(
                    pid, earliest_event, latest_event,
                )
                and not self.relation_types_between(person_id, pid)
            ]

            if admissible:
                target_id = self._death_before_family_target(
                    person_id, admissible, spouses, movable_children,
                    siblings_by,
                )
            else:
                # No same-named identity can be the adult: mint one, which is
                # the plan's conservative fallback (a duplicate a human can
                # merge beats a wrong merge).
                target_id = self._mint_adult_identity_for_family(person_id)
            if target_id is None:
                ambiguous = sorted(admissible, key=lambda pid: int(pid[1:]))
                note = (
                    "Family consistency pass withheld this person's recorded "
                    f"family: {len(ambiguous)} same-named identities could be "
                    "the adult it belongs to -- verify against the source "
                    "documents."
                )
                for other_id in ambiguous:
                    other = self._people[other_id]
                    other_note = (
                        "Family consistency pass withheld the recorded family of "
                        f"{person.display_name()}: {len(ambiguous)} same-named "
                        "identities could be the adult it belongs to -- verify "
                        "against the source documents."
                    )
                    if other_note not in other.notes:
                        other.notes.append(other_note)
                for spouse_id in spouses:
                    self.withhold_relationship(
                        person_id, spouse_id, "spouse", note,
                    )
                for child_id in children:
                    self.withhold_relationship(
                        person_id, child_id, "parent-child", note,
                    )
                self._record_consistency_change(
                    changes, logger,
                    action="withhold-family",
                    reason="ambiguous-target",
                    person_id=person_id,
                    related_ids=tuple(sorted(ambiguous, key=lambda p: int(p[1:]))),
                    # Years only, per this pass's ledger contract: the whole
                    # point of the line is that it is pasteable into a bug
                    # report with no name, day or month in it.
                    birth_year=str(birth_year),
                    death_year=str(death.year),
                )
                continue

            if target_id == person_id:  # defensive: a target is never the subject
                continue
            if any(
                self.would_create_cycle(target_id, child_id)
                for child_id in movable_children
            ):
                # Re-pointing one of these child edges at the adult would make
                # the adult their own descendant. Leave the whole shape for a
                # human rather than moving half a family.
                continue
            self._move_family_to_identity(
                person_id, target_id, spouses, movable_children,
            )
            target = self._people[target_id]
            moved_note = (
                "Family consistency pass moved this person's recorded marriage "
                f"and children to {target.display_name()}, the adult identity the "
                f"source records for them: the earliest dated family event "
                f"({earliest_event}) follows this person's death ({death.year}) "
                "-- verify against the source documents."
            )
            target_note = (
                "Family consistency pass moved "
                f"{person.display_name()}'s recorded marriage and children onto "
                f"this identity: their earliest dated family event "
                f"({earliest_event}) follows that person's death "
                f"({death.year}) -- verify against the source documents."
            )
            for recipient, note in ((person, moved_note), (target, target_note)):
                if note not in recipient.notes:
                    recipient.notes.append(note)
            self._record_consistency_change(
                changes, logger,
                action="reattach-family",
                reason="death-before-family",
                person_id=person_id,
                related_ids=(target_id,),
                birth_year=str(birth_year),
                death_year=str(death.year),
            )

    def _dated_marriage_years(self, person_id: str) -> list[int]:
        """The stated years of this person's recorded marriages only.

        Same source as ``_dated_family_event_years`` (every recorded union,
        edge or not), separated because the borrowed-death pass needs the
        marriage on its own: a dated marriage names this person as a
        participant, while a child edge is a name-only attribution."""
        return [
            year
            for year in self._recorded_marriage_years_by_person().get(person_id, ())
            if year is not None
        ]

    def _death_before_family_target_admissible(
        self, other_id: str, earliest_event: int, latest_event: int,
    ) -> bool:
        """Can this same-named identity be the adult the family belongs to?

        Two arithmetic refusals, both from stated data only: a stated death
        before the family's last dated event (the identity is not alive when
        the family it holds was formed), and a stated birth too late to be an
        adult at the family's first dated event (``sanity``'s own 12-year
        floor, the same one its parent-child and marriage checks use). A
        missing value is silence, never a refusal."""
        other = self._people[other_id]
        other_death = parse_date(other.death_year)
        if other_death is not None and other_death.year < latest_event:
            return False
        other_birth = _extract_year(other.birth_year)
        if other_birth is not None and other_birth > earliest_event - MIN_MARRIAGE_AGE_YEARS:
            return False
        return True

    def _death_before_family_target(
        self, person_id: str, admissible: list[str],
        spouses: list[str], children: list[str],
        siblings_by: dict[str, set[str]] | None = None,
    ) -> str | None:
        """The one identity the family belongs to, or None when two or more
        identities match the same tier (see the pass docstring for the four
        tiers). The caller only asks when ``admissible`` is non-empty; the
        minted-adult fallback belongs to the caller, so this stays a pure
        decision."""
        spouses_by = self._family_index()[0]
        corroborated = [
            other_id for other_id in admissible
            if any(
                other_id in spouses_by.get(spouse_id, ())
                # A recorded marriage is the source's own statement that the
                # pair are spouses, and it survives a refused spouse EDGE (the
                # measured shape: the marriage row names both, the per-document
                # gate rejected the edge, so only ``_marriages`` holds it).
                or frozenset({other_id, spouse_id}) in self._marriages
                for spouse_id in spouses
            )
            or any(
                other_id in self._recorded_parents(child_id)
                for child_id in children
            )
        ]
        if len(corroborated) == 1:
            return corroborated[0]
        if len(corroborated) > 1:
            return None

        birth_identified = [
            other_id for other_id in admissible
            if self._birth_data_positively_agrees(person_id, other_id)
        ]
        if len(birth_identified) == 1:
            return birth_identified[0]
        if len(birth_identified) > 1:
            return None

        # 3. The same family unit, stated by the source. The identity's own
        # recorded family demonstrably overlaps this family: a shared recorded
        # partner, a shared child, or a child recorded as a sibling of one of
        # these children. The measured adult fragment is exactly this -- a
        # same-named mother whose child is a sibling of this family's child,
        # from the same register page -- while a same-named adult with a
        # genuinely different family has none of those links and stays
        # refused. No blankness requirement: the candidate has already passed
        # ``_death_before_family_target_admissible`` (no death before the
        # family, no birth too late for it), and a stated place or birth is
        # not a contradiction of the family the way a stated death is -- the
        # measured fragment carries a birth PLACE from another same-named
        # person's document, which is a contamination note, never evidence
        # that the family is someone else's. Ranked above the blank-placeholder
        # tier because a stated family link is evidence, not merely absence of
        # conflict.
        same_unit = [
            other_id for other_id in admissible
            if self._shares_recorded_family_unit(
                other_id, spouses, children, siblings_by,
            )
        ]
        if len(same_unit) == 1:
            return same_unit[0]
        if len(same_unit) > 1:
            return None

        placeholders = [
            other_id for other_id in admissible
            if self._has_no_vital_facts(other_id)
            and not self._has_family_structure(other_id)
        ]
        if len(placeholders) == 1:
            return placeholders[0]
        return None

    def _shares_recorded_family_unit(
        self, other_id: str, spouses: list[str], children: list[str],
        siblings_by: dict[str, set[str]] | None = None,
    ) -> bool:
        """Does this identity's own recorded family overlap the family being
        moved, by a link the SOURCE states? (tier 4 of the target search.)

        Three links, any one sufficient, and never a name:

        * a shared child;
        * a shared recorded partner -- a spouse edge or a recorded union, the
          same union the family's own marriage row lives in;
        * a child of this identity recorded as a SIBLING of one of the family's
          children (``siblings_by``: the explicit sibling edges, built once by
          the pass). This is the measured adult fragment's link: the register
          page states the two children as siblings of one couple, so the two
          same-named mothers are one woman, and the one with a stated death is
          the one the death refutes.

        A same-named adult with a separate family shares none of these, so the
        tier stays silent and the family is withheld -- a duplicate a human can
        merge beats a wrong merge (INV-02)."""
        if any(
            child_id in self._indexed_children_of(other_id) for child_id in children
        ):
            return True
        other_spouses = set(self._indexed_spouses_of(other_id))
        for key in self._marriages:
            if other_id in key:
                other_spouses.update(pid for pid in key if pid != other_id)
        if other_spouses & set(spouses):
            return True
        if siblings_by is None:
            siblings_by = {}
            for rel in self.relationships():
                if rel.type != "sibling":
                    continue
                siblings_by.setdefault(rel.person_a, set()).add(rel.person_b)
                siblings_by.setdefault(rel.person_b, set()).add(rel.person_a)
        siblings_of_family = set()
        for child_id in children:
            siblings_of_family.update(siblings_by.get(child_id, ()))
        return bool(set(self._indexed_children_of(other_id)) & siblings_of_family)

    def _mint_adult_identity_for_family(self, person_id: str) -> str:
        """Create a distinct same-name identity with no death for a family
        that has no identifiable adult, and return its id.

        The name spellings, sex and generation come from the death-correct
        person (the name the source states for the family); no vital fact is
        copied, because none of the dead person's dates describe the adult and
        inventing one would be a guess. Deliberately NOT added to
        ``_identity_index``: the crawl is over and there is no canonical
        suffix to index under, exactly like ``_split_off_spouse_cluster``.
        Bumps both D085 counters (a new Person and the edge moves that
        follow)."""
        original = self._people[person_id]
        new_id = self._new_id()
        new_person = Person(
            id=new_id,
            primary_given=original.primary_given,
            primary_surname=original.primary_surname,
            given_names=set(original.given_names),
            surnames=set(original.surnames),
            sex=original.sex,
            depth_discovered=original.depth_discovered,
            notes=[
                "Identity kept distinct from another same-named person: created "
                "for a recorded family whose earliest dated event follows the "
                "other identity's death, with no identifiable adult to move the "
                "family onto -- verify this split is correct."
            ],
        )
        self._people[new_id] = new_person
        self.g.add_node(new_id)
        if person_id in self._generation:
            self._generation[new_id] = self._generation[person_id]
        self._identity_version += 1
        self._topology_version += 1
        return new_id

    def _move_family_to_identity(
        self, person_id: str, target_id: str,
        spouses: list[str], children: list[str],
    ) -> None:
        """Move every spouse edge, recorded marriage and child edge off
        ``person_id`` onto ``target_id``, preserving each edge's evidence.

        The whole family moves, not just the dated part: the person died
        before reaching adulthood, so none of it can be theirs. The caller
        passes the family it already read from the pass's index, so the move
        costs one walk over this person's own edges. Bumps the topology
        counter once for the edge set (D085); the marriage record moves with
        its edge so the export still carries the MARR data.

        The recorded unions are moved by ENDPOINT, not by the ``spouses``
        list: sub-passes 2-5 and the merge guard may re-key a union's other
        endpoint between the snapshot the caller read and this move (the
        measured corpus: the infant's 1875 union named the 1837-death Ludwig
        fragment at move time and the adult Ludwig after that fragment's own
        reattachment). A person who cannot have had a family must carry no
        marriage record whichever same-named partner the union names right
        now, so every union with ``person_id`` as an endpoint follows the
        person onto the adult. Idempotent: afterwards no union names
        ``person_id``."""
        for spouse_id in spouses:
            self._move_spouse_edges(person_id, target_id, spouse_id)
        for key in [
            key for key in self._marriages if person_id in key
        ]:
            other = next(iter(key - {person_id}), None)
            if other is None or other == target_id:
                continue
            self._move_marriage(person_id, target_id, other)
        for child_id in children:
            self._move_child_edge(person_id, target_id, child_id)
        self._topology_version += 1

    def _split_concurrent_union_fathers(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Split one father's two CONCURRENT recorded unions onto two
        same-named identities (M061/S02).

        The measured shape: one name has children by two wives whose stated
        birth years interleave, and nothing else distinguishes the men -- the
        source gives no marriage row, no name drift and no birth data that
        would route the second family elsewhere, so the crawl merged both
        fathers into one Person with two wives. The children's dates are the
        structural evidence: one man cannot have been having children by two
        women at once, so the interleaving windows are the source's own
        statement that two same-named men are in play.

        A candidate is a Person whose ``sex`` is not stated female (the
        census's father-side rule: a stated mother is the spouse-conflict
        pass's shape, not this one) with EXACTLY two recorded unions. A union
        is the ``(subject, co-parent)`` pair a child's recorded parent rows
        spell, taken from the parent-child view; a child whose second parent
        cell is not recorded is NEVER a union -- the engine must not mint an
        identity out of an absent mother cell -- and a co-parent stated male
        is refused for the same reason. Each union must hold at least
        ``MIN_DATED_CHILDREN_PER_CONCURRENT_UNION`` dated children; a stated
        birth cell with no parseable year refuses the whole candidate (the
        census's ``unparseable_date`` refusal).

        The documented overlap predicate (see ``_windows_are_concurrent``),
        identical to the M061/S01 census: more than one shared calendar year,
        or at least one birth strictly inside the other union's window. Two
        unions whose windows only touch, are one year apart, or are further
        apart refuse -- that is a serial remarriage, the guard this pass must
        never relax. Two union partners carrying one canonical name, or joined
        by any recorded edge, also refuse: that is one woman recorded twice or
        a structurally impossible pair, never two men's wives.

        The older union (earliest first dated child; ties broken by the lower
        co-parent id, i.e. the first recorded) stays on the original father.
        The other union's spouse edge, recorded marriage/provenance and
        children move onto a fresh same-named identity minted by
        ``_mint_concurrent_union_father_identity``; the machinery's existing
        ``distinct-from-{id}`` vocabulary (via
        ``resolve_degenerate_same_name_child_suffix``) gates the mint, so the
        new identity is the same kind of reviewable same-name split every
        other identity decision produces. Both fathers carry an explanatory
        note. The pair is deliberately NOT merged back:
        ``_duplicate_merge_allowed`` refuses a pair that holds disjoint
        concurrent unions (``_holds_concurrent_union_evidence``), which is
        what keeps a second reconcile call -- whose duplicate merge runs
        BEFORE this pass -- from re-fusing them.

        Idempotent: after the move the original father holds one union and
        the new father holds one union, so neither is a candidate on the next
        call. Bumps both D085 counters through the mint and the edge moves.
        The ledger line is names-free: person ids only, no name, place or
        document text (INV-05)."""
        children_by = self._family_index()[1]
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if person_id not in self._people:
                continue
            person = self._people[person_id]
            if person.sex == "F":
                continue
            unions = self._union_children_by_partner(person_id, children_by)
            if len(unions) != 2:
                # Exactly two unions: a third recorded partner makes "which
                # union belongs to which man" a guess, so the shape stays
                # for a human until the evidence names the pairing.
                continue
            first_partner, second_partner = sorted(
                unions, key=lambda pid: int(pid[1:])
            )
            if self.relation_types_between(first_partner, second_partner):
                # Two wives joined by a recorded edge is the census's
                # ``direct_edge`` refusal: the pair is structurally
                # impossible as two concurrent unions, so no split.
                continue
            if self._union_partners_share_name(
                first_partner, second_partner, variant_table,
            ):
                # One woman (or her same-named fragments) recorded twice is
                # the census's ``same_mother`` refusal.
                continue
            windows: dict[str, list[int]] = {}
            for partner_id, child_ids in unions.items():
                window = self._dated_union_window(child_ids)
                if window is None:
                    # Missing dates, fewer than the minimum dated children,
                    # or an unparseable stated date: absence of evidence is
                    # never a split signal.
                    break
                windows[partner_id] = window
            if len(windows) != 2:
                continue
            if not _windows_are_concurrent(
                windows[first_partner], windows[second_partner]
            ):
                # Adjacent, touching or separated windows are the documented
                # remarriage guard.
                continue

            kept_partner, moved_partner = self._older_union_partner(
                first_partner, second_partner, windows,
            )
            if self.resolve_degenerate_same_name_child_suffix(
                person_id, person.primary_given, person.primary_surname,
                variant_table,
            ) is None:
                # The name is not matchable (D-08), so no same-name identity
                # can be minted for it and the split would invent noise.
                continue

            new_id = self._mint_concurrent_union_father_identity(person_id)
            moved_children = list(unions[moved_partner])
            self._move_spouse_edges(person_id, new_id, moved_partner)
            for child_id in moved_children:
                self._move_child_edge(person_id, new_id, child_id)
            # One bump for the edge moves (D085); the mint bumped identity and
            # topology for the node itself.
            self._topology_version += 1

            kept_window = windows[kept_partner]
            moved_window = windows[moved_partner]
            self._add_concurrent_union_split_notes(
                person_id, new_id, kept_partner, moved_partner,
                kept_window, moved_window,
            )
            self._record_consistency_change(
                changes, logger,
                action="split-concurrent-union-father",
                reason="overlapping-childbearing-windows",
                person_id=person_id,
                related_ids=(new_id,),
            )

    def _union_children_by_partner(
        self, person_id: str, children_by: dict[str, list[str]] | None = None,
    ) -> dict[str, list[str]]:
        """``{co-parent id: [child ids]}`` for this person's recorded unions.

        A union is the pair a child's parent rows spell: the child must record
        exactly two parents, this person and one other, and the other must not
        be stated male (a father's union needs a female-or-unknown co-parent).
        A child with only this person recorded has an ABSENT second parent
        cell -- the census's unrecorded bucket, and explicitly not a union the
        split may mint an identity from. Deterministic id order throughout.

        Each child appears at most ONCE per union. ``_family_index()``'s child
        list is built from relationship ROWS, so a child recorded by two
        documents appears twice; counting those entries made a single dated
        child satisfy ``MIN_DATED_CHILDREN_PER_CONCURRENT_UNION`` (M061/S05
        finding, measured on the Karl replay where the Dorothea union held one
        child with two evidence rows). The gate is dated CHILDREN, matching
        the M061/S01 census, which groups by child. Deduplicating here fixes
        both readers of this helper: the split and the duplicate-merge guard
        (``_holds_concurrent_union_evidence``)."""
        children = (
            children_by.get(person_id, ())
            if children_by is not None
            else self._indexed_children_of(person_id)
        )
        unions: dict[str, list[str]] = {}
        seen: dict[str, set[str]] = {}
        for child_id in children:
            co_parents = self._recorded_parents(child_id) - {person_id}
            if len(co_parents) != 1:
                continue
            (partner_id,) = co_parents
            partner = self._people.get(partner_id)
            if partner is None or partner.sex == "M":
                continue
            recorded = seen.setdefault(partner_id, set())
            if child_id in recorded:
                continue
            recorded.add(child_id)
            unions.setdefault(partner_id, []).append(child_id)
        for child_ids in unions.values():
            child_ids.sort(key=lambda pid: int(pid[1:]))
        return unions

    def _dated_union_window(self, child_ids: list[str]) -> list[int] | None:
        """This union's childbearing window as sorted stated birth years.

        Returns None when the union cannot produce a window: a child's stated
        birth cell carries no parseable year (the census's
        ``unparseable_date`` refusal), or fewer than
        ``MIN_DATED_CHILDREN_PER_CONCURRENT_UNION`` children state a year. A
        missing date is silence, never evidence."""
        years: list[int] = []
        for child_id in child_ids:
            child = self._people.get(child_id)
            if child is None:
                return None
            year = _extract_year(child.birth_year)
            if child.birth_year and year is None:
                return None
            if year is not None:
                years.append(year)
        if len(years) < MIN_DATED_CHILDREN_PER_CONCURRENT_UNION:
            return None
        return sorted(years)

    def _union_partners_share_name(
        self, first_id: str, second_id: str, variant_table: VariantTable,
    ) -> bool:
        """Do two co-parents carry one canonical matchable name?

        Two union mothers who are one woman (or her same-named fragments) are
        the census's ``same_mother`` refusal, never two concurrent unions.
        Uses the same ``person_identity_key`` vocabulary -- and the same
        variant table -- as every identity decision; a non-matchable key
        (D-08) is not a shared name."""
        first, second = self._people[first_id], self._people[second_id]
        first_key = person_identity_key(
            first.primary_given, first.primary_surname, variant_table,
        )
        second_key = person_identity_key(
            second.primary_given, second.primary_surname, variant_table,
        )
        if not (first_key.is_matchable and second_key.is_matchable):
            return False
        return (first_key.given, first_key.surname) == (
            second_key.given, second_key.surname,
        )

    def _older_union_partner(
        self, first_partner: str, second_partner: str,
        windows: dict[str, list[int]],
    ) -> tuple[str, str]:
        """Which union stays on the original father: ``(kept, moved)``.

        The older union (earliest first dated child) stays. A tie on the
        first year is broken by the lower co-parent id -- the first-recorded
        union -- so the choice is deterministic and never a guess about the
        men's ages."""
        if (windows[first_partner][0], int(first_partner[1:])) <= (
            windows[second_partner][0], int(second_partner[1:]),
        ):
            return first_partner, second_partner
        return second_partner, first_partner

    def _mint_concurrent_union_father_identity(self, person_id: str) -> str:
        """Create the distinct same-named father the moved union belongs to.

        Name spellings, sex and generation come from the original father --
        the name the source states for both men. No vital fact is copied:
        none of the surviving father's dates are known to describe the second
        man, and inventing one would be a guess. Deliberately NOT added to
        ``_identity_index``: this is the post-crawl ``distinct-from-{id}``
        vocabulary, exactly like ``_split_off_spouse_cluster`` and
        ``_mint_adult_identity_for_family`` -- the crawl is over and there is
        no canonical suffix to index the duplicate spelling under (and
        indexing ``distinct-from-P<n>`` would canonicalize a three-digit id to
        a birth year). Bumps both D085 counters."""
        original = self._people[person_id]
        new_id = self._new_id()
        new_person = Person(
            id=new_id,
            primary_given=original.primary_given,
            primary_surname=original.primary_surname,
            given_names=set(original.given_names),
            surnames=set(original.surnames),
            sex=original.sex,
            depth_discovered=original.depth_discovered,
            notes=[
                "Identity kept distinct from another same-named person: created "
                "for the other of two concurrent recorded unions whose dated "
                "children interleave with the surviving identity's -- verify "
                "this split is correct."
            ],
        )
        self._people[new_id] = new_person
        self.g.add_node(new_id)
        if person_id in self._generation:
            self._generation[new_id] = self._generation[person_id]
        self._identity_version += 1
        self._topology_version += 1
        return new_id

    def _add_concurrent_union_split_notes(
        self, person_id: str, new_id: str,
        kept_partner: str, moved_partner: str,
        kept_window: list[int], moved_window: list[int],
    ) -> None:
        """Record on BOTH fathers why the union was split (years only).

        Neither note names a document or quotes source text; like every other
        family-consistency note it states the arithmetic that justified the
        move so a reviewer can check it against the export."""
        original = self._people[person_id]
        new_father = self._people[new_id]
        kept_partner_person = self._people[kept_partner]
        moved_partner_person = self._people[moved_partner]
        original_note = (
            "Family consistency pass split this person's two recorded unions "
            "onto two same-named identities: the union with "
            f"{kept_partner_person.display_name()} (children born "
            f"{kept_window[0]}-{kept_window[-1]}) and the union with "
            f"{moved_partner_person.display_name()} (children born "
            f"{moved_window[0]}-{moved_window[-1]}) have overlapping "
            "childbearing windows, so one man cannot be the father of both "
            "-- the second union's spouse and children moved to "
            f"{new_father.display_name()} -- verify against the source "
            "documents."
        )
        new_note = (
            "Family consistency pass created this same-named identity for one "
            "recorded union of "
            f"{original.display_name()}: its children (born "
            f"{moved_window[0]}-{moved_window[-1]}) interleave with the other "
            f"union's children (born {kept_window[0]}-{kept_window[-1]}), so "
            "the source states two same-named men rather than one man with "
            "two wives -- verify against the source documents."
        )
        for recipient, note in ((original, original_note), (new_father, new_note)):
            if note not in recipient.notes:
                recipient.notes.append(note)

    def _holds_concurrent_union_evidence(
        self, first_id: str, second_id: str,
    ) -> bool:
        """Do two same-named identities hold DISJOINT concurrent unions?

        This is the duplicate-merge guard the concurrent-union split needs:
        after the split, each father owns one union and the two unions' dated
        windows overlap, so ``_duplicate_merge_allowed`` must refuse to fuse
        them back on the next reconcile call. The check is the split's own
        predicate applied across the pair: each identity must hold at least
        one union with a full dated window, the partner sets must be disjoint
        (shared partners are one family recorded twice, the ordinary merge
        shape), and at least one cross pair of windows must be concurrent.
        Read-only; no counters are bumped."""
        first_unions = self._union_children_by_partner(first_id)
        second_unions = self._union_children_by_partner(second_id)
        if not first_unions or not second_unions:
            return False
        if set(first_unions) & set(second_unions):
            return False
        first_windows = [
            window
            for children in first_unions.values()
            if (window := self._dated_union_window(children)) is not None
        ]
        second_windows = [
            window
            for children in second_unions.values()
            if (window := self._dated_union_window(children)) is not None
        ]
        return any(
            _windows_are_concurrent(left, right)
            for left in first_windows
            for right in second_windows
        )

    def _link_child_birth_death_records(
        self, variant_table: VariantTable,
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Link a child's separate birth and death records when they are the
        same person: same canonical name, the death falls after the birth
        inside ``MAX_CHILD_EVENT_LINK_YEARS``, the parent pair corroborates
        one child, and exactly one death identity matches.

        M081/S02: a death in the SAME calendar year as the birth links too,
        but only when its day-resolution figure is on or after the birth's.
        An infant who died days after birth (b. 25 Feb / d. 27 Feb of one
        year) is one person; a death recorded earlier in the same year than
        the birth is a lifespan data error, not a merge, so it stays two
        nodes (INV-02: exact date comparison only, never a guess).

        M094/S02 widens two guards that the death-register corpus exposed:

        * the parent pair no longer has to be an exact set match. The death
          register's mother cell is frequently the father's OWN mother (the
          grandmother), so the death identity states either a different
          mother or (after the grandmother gate withholds that edge) the
          father alone. ``_birth_death_parent_corroboration`` accepts the
          shared-father subset and the grandparent-cell signature, and the
          contradicting cell is withheld before the merge so the survivor
          keeps the family's recorded mother;
        * the former ``len(matches) != 1`` refusal is replaced by exact
          same-calendar-year disambiguation: two same-named infant siblings
          (the two-Johann shape) each fold onto their own same-year birth,
          while a death two births claim equally -- or a second death in
          another year for one birth identity (R099's two-distinct-death-
          events signal) -- stays separate. Only year/day arithmetic, no
          similarity measure (INV-02).

        M094/S04 adds the CROSS-YEAR tier the real corpus needed: when the
        same-calendar-year disambiguation finds no candidate at all (the
        measured 14-month pair, b. 31 Aug 1866 / d. 20 Oct 1867, competing
        with a same-named death of a different household that the origin
        channel also corroborates), the death row's own ``Father`` cell
        decides -- see ``_unique_father_cell_partner``. It folds only when
        exactly one admitted death names the birth's father AND that death's
        own unique father-agreeing birth is this one, so the ambiguity
        classes stay two people."""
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
                    if not _birth_death_lifespan_allows(birth, death):
                        continue
                    if (
                        self._birth_death_parent_corroboration(birth_id, death_id)
                        is None
                    ):
                        continue
                    matches.append(death_id)
                if not matches:
                    if self._fold_near_miss(birth_id, deaths):
                        logger.debug(
                            "[family-consistency] action=fold-skip "
                            "reason=no-parent-corroboration person=%s",
                            birth_id,
                        )
                    continue
                death_id = matches[0]
                if len(matches) > 1:
                    # Two or more death identities are in the window: only a
                    # death in the SAME calendar year that is the unique
                    # closest one -- and whose own unique closest same-year
                    # birth is this one -- folds. Mutuality is what keeps the
                    # two-infant shape safe: a death two births claim equally
                    # stays separate.
                    candidate = self._unique_same_year_partner(
                        birth_id, matches, anchor_is_birth=True,
                    )
                    if candidate is not None:
                        if self._unique_same_year_partner(
                            candidate, births, anchor_is_birth=False,
                        ) != birth_id:
                            logger.debug(
                                "[family-consistency] action=fold-skip "
                                "reason=death-claimed-by-another-birth "
                                "person=%s candidates=%d",
                                birth_id, len(matches),
                            )
                            continue
                    else:
                        # M094/S04 cross-year arm: a register death in the
                        # NEXT calendar year (the measured 14-month pair,
                        # b. 31 Aug 1866 / d. 20 Oct 1867) has no same-year
                        # candidate at all, so the parent cells decide.
                        candidate = self._unique_father_cell_partner(
                            birth_id, matches, births,
                            variant_table=variant_table,
                        )
                        if candidate is None:
                            logger.debug(
                                "[family-consistency] action=fold-skip "
                                "reason=cross-year-ambiguous person=%s "
                                "candidates=%d",
                                birth_id, len(matches),
                            )
                            continue
                    death_id = candidate
                if death_id not in self._people:
                    continue
                contradicting = self._birth_death_parent_corroboration(
                    birth_id, death_id,
                )
                if contradicting is None:
                    continue
                if contradicting:
                    self._withhold_death_register_grandparent_cell(
                        birth_id, death_id, contradicting, changes, logger,
                    )
                self._merge_identity(
                    birth_id, death_id, "child-birth-death-linked", changes, logger,
                )

    def _fold_near_miss(
        self, birth_id: str, death_ids: list[str],
    ) -> bool:
        """Is any death identity inside this birth's lifespan window at all?

        Used only to decide whether a refusal deserves a DEBUG line: the
        silence of a birth with no same-named death near it is uninteresting,
        while a same-named death the parent cells refused is exactly the
        question a maintainer asks when a death-only identity survives.
        Read-only."""
        birth = self._people.get(birth_id)
        if birth is None or not birth.birth_year:
            return False
        anchor = parse_date(birth.birth_year)
        if anchor is None:
            return False
        for death_id in death_ids:
            death = self._people.get(death_id)
            if death is None or not death.death_year:
                continue
            date = parse_date(death.death_year)
            if date is not None and _birth_death_lifespan_allows(anchor, date):
                return True
        return False

    def _birth_death_parent_corroboration(
        self, birth_id: str, death_id: str,
    ) -> tuple[str, ...] | None:
        """Which recorded parent edges of the death identity contradict the
        birth identity's family, or ``None`` when the two do not corroborate
        one child.

        The original contract is the exact parent-set comparison (INV-02):
        equal sets corroborate, disjoint or differently-stated sets refuse.
        M094/S02 adds the two asymmetric shapes a death register produces,
        both decided on recorded parent IDS only -- never a name similarity
        measure:

        * the death identity states FEWER parent cells than the birth
          identity (typically the father alone, because the mother cell's
          edge was withheld as the grandmother). A strict subset sharing at
          least one parent is missing data, not a second family;
        * the death identity's one extra cell names a parent of the shared
          parent (the register's grandmother-as-mother shape). The shared
          father cell is the positive corroboration; the extra cell is the
          known contradiction, returned so the caller can withhold it before
          the merge instead of grafting it onto the survivor.

        M094/S04 adds the origin-corroborated disjoint arm: a b-less death
        identity whose recorded parents all belong to a DIFFERENT family
        (the measured wrong-family mother edge, or the grandparent couple a
        father-generation resolution picked before the child's own birth row
        was processed) still corroborates one child when the death row's own
        stated ORIGIN -- or, when the register states no origin separately,
        the death event's own recorded place -- equals the birth identity's
        recorded birth place. That place comparison is the S01 origin
        channel's positive, equality-only comparison (``normalize_place``),
        and every recorded parent edge of the death identity is returned so
        the caller withholds it before the merge; the survivor keeps ONLY the
        birth identity's family. The arm requires a b-less death identity and
        a normalized-equal place pair, never a similarity measure (INV-02).
        A death identity whose recorded parent IS the birth identity is the
        degenerate same-name father/son shape (the father is the child's own
        recorded parent), never a fold: that pair must stay two people.

        A side that states no parents is left alone unless both sides are
        equally empty (the pre-M094/S02 equal-set behaviour), and two shared
        parents or two extra cells are outside this shape and refuse.
        Returns the recorded parent ids to withhold (empty for the
        equal/subset arms)."""
        birth_parents = set(self.parents_of(birth_id))
        death_parents = set(self.parents_of(death_id))
        if birth_parents == death_parents:
            return ()
        shared = birth_parents & death_parents
        if not shared:
            # A side that states no parents is left alone unless both sides
            # are equally empty (the equal-set arm above already returns ()
            # for that case). The origin-corroborated arm is about a b-less
            # death identity whose recorded parents belong to a DIFFERENT
            # family, so it requires BOTH sides to state parents: a
            # parentless death identity whose origin/event place happens to
            # equal the birth identity's birth place must not fold on name +
            # window + place equality alone (M094 review: the grandfather/
            # father-onto-son self-loop class).
            if not death_parents or not birth_parents:
                return None
            death = self._people.get(death_id)
            birth = self._people.get(birth_id)
            death_place = None
            if death is not None:
                death_place = death.death_origin_place or death.death_place
            if (
                death is not None
                and birth is not None
                and birth_id not in death_parents
                and death_place
                and birth.birth_place
                and not death.birth_year
                and not death.birth_place
                and normalize_place(death_place)
                == normalize_place(birth.birth_place)
            ):
                return tuple(sorted(death_parents))
            return None
        if death_parents < birth_parents:
            return ()
        extras = death_parents - birth_parents
        if len(shared) != 1 or len(extras) != 1:
            return None
        (shared_parent,) = shared
        (extra_parent,) = extras
        # The shared parent is the father in the register shape; a recorded
        # F label means the shared cell is the mother and the "grandparent"
        # reading does not hold, so refuse rather than guess (D-14/INV-02).
        shared_person = self._people.get(shared_parent)
        if shared_person is not None and shared_person.sex == "F":
            return None
        if extra_parent not in self.parents_of(shared_parent):
            return None
        return (extra_parent,)

    def _fold_window_admits(self, birth_id: str, death_id: str) -> bool:
        """The fold's own admission test for one birth/death identity pair:
        both are present, the birth is dated and death-less, the death is
        dated and states no birth data, the death falls inside
        ``_birth_death_lifespan_allows``, and their recorded parent cells
        corroborate one child (``_birth_death_parent_corroboration``).
        Read-only."""
        birth = self._people.get(birth_id)
        death = self._people.get(death_id)
        if birth is None or death is None:
            return False
        if not birth.birth_year or birth.death_year:
            return False
        if not death.death_year or death.birth_year or death.birth_place:
            return False
        birth_date = parse_date(birth.birth_year)
        death_date = parse_date(death.death_year)
        if birth_date is None or death_date is None:
            return False
        if not _birth_death_lifespan_allows(birth_date, death_date):
            return False
        return self._birth_death_parent_corroboration(birth_id, death_id) is not None

    def _recorded_parent_given_keys(
        self, person_id: str, variant_table: VariantTable,
    ) -> tuple[set[str], set[str]]:
        """The canonical given-name keys of this person's recorded parents
        -- (every parent, the stated-male subset). Read-only.

        Uses the same ``person_identity_key`` + reviewed variant table every
        other identity decision uses, so the comparison is curated equality
        (Johann/Johannes), never a similarity measure (INV-02)."""
        every: set[str] = set()
        males: set[str] = set()
        for parent_id in self.parents_of(person_id):
            parent = self._people.get(parent_id)
            if parent is None:
                continue
            key = person_identity_key(
                normalize_display_casing(parent.primary_given),
                normalize_display_casing(parent.primary_surname),
                variant_table,
            )
            if not key.is_matchable:
                continue
            every.add(key.given)
            if parent.sex == "M":
                males.add(key.given)
        return every, males

    def _father_cell_agrees(
        self, birth_id: str, death_id: str, variant_table: VariantTable,
    ) -> bool:
        """Do the two records' parent cells name the same father?

        A columnar death register's ``Father`` cell states the DECEASED's
        father, so for one child's birth and death rows it names the same man
        twice. When both sides state a male parent the comparison is on those
        recorded fathers; otherwise it falls back to the whole recorded
        parent-name set. Either way it is canonical given-name equality, so
        the register's grandmother-as-mother cell (which repeats the mother's
        given name) can satisfy the fallback while a genuinely different
        household (another father with another name) cannot."""
        birth_every, birth_males = self._recorded_parent_given_keys(
            birth_id, variant_table,
        )
        death_every, death_males = self._recorded_parent_given_keys(
            death_id, variant_table,
        )
        if birth_males and death_males:
            return bool(birth_males & death_males)
        return bool(birth_every & death_every)

    def _unique_father_cell_partner(
        self, birth_id: str, death_ids: list[str], births: list[str],
        *, variant_table: VariantTable,
    ) -> str | None:
        """The unique CROSS-YEAR death identity whose recorded father cell
        names this birth identity's father, or ``None``.

        ``_unique_same_year_partner`` disambiguates the two-Johann shape by
        exact calendar year. A register death that falls in the NEXT year (the
        measured 14-month pair) has no same-year candidate at all, so that
        guard leaves the whole pair split even though the death row's father
        cell names the birth's father. This arm is the same disambiguation one
        step weaker, and it stays narrow by requiring BOTH directions: among
        the death identities the lifespan window and parent corroboration
        admit, exactly ONE must agree on the father, and that death's own
        unique father-agreeing birth must be this one. Two agreeing deaths, or
        a death two births claim equally, refuse -- R099's
        two-distinct-death-events signal is preserved, and the pair stays two
        people (INV-02: no similarity measure, no nearest-neighbour guess)."""
        agreeing = [
            candidate_id for candidate_id in death_ids
            if candidate_id != birth_id
            and self._fold_window_admits(birth_id, candidate_id)
            and self._father_cell_agrees(birth_id, candidate_id, variant_table)
        ]
        if len(agreeing) != 1:
            return None
        only = agreeing[0]
        back = [
            other_birth_id for other_birth_id in births
            if other_birth_id != only
            and self._fold_window_admits(other_birth_id, only)
            and self._father_cell_agrees(
                other_birth_id, only, variant_table,
            )
        ]
        if len(back) != 1 or back[0] != birth_id:
            return None
        return only

    def _unique_same_year_partner(
        self, anchor_id: str, candidate_ids: list[str], *, anchor_is_birth: bool,
    ) -> str | None:
        """The unique same-calendar-year candidate closest to ``anchor_id``
        under exact date arithmetic, or ``None``.

        ``anchor_is_birth`` selects the direction: a birth looks for its
        death identity and a death for its birth identity, so the caller can
        require MUTUAL uniqueness before folding. Two guards make this the
        narrow M094/S02 disambiguation rather than a nearest-neighbour
        match: only a candidate in the SAME calendar year qualifies (a
        candidate in another year leaves the pair ambiguous, which preserves
        R099's two-distinct-death-events signal for one birth identity), and
        a tie between two candidates refuses. Exact year/day arithmetic only
        -- never a similarity measure (INV-02)."""
        anchor = self._people.get(anchor_id)
        if anchor is None:
            return None
        anchor_date = parse_date(
            anchor.birth_year if anchor_is_birth else anchor.death_year
        )
        if anchor_date is None:
            return None
        ranked: list[tuple[int, int, str]] = []
        for candidate_id in candidate_ids:
            if candidate_id == anchor_id or candidate_id not in self._people:
                continue
            candidate = self._people[candidate_id]
            candidate_date = parse_date(
                candidate.death_year if anchor_is_birth else candidate.birth_year
            )
            if candidate_date is None or candidate_date.year != anchor_date.year:
                continue
            if anchor_is_birth:
                birth_id, death_id = anchor_id, candidate_id
                birth_date, death_date = anchor_date, candidate_date
            else:
                birth_id, death_id = candidate_id, anchor_id
                birth_date, death_date = candidate_date, anchor_date
            if not _birth_death_lifespan_allows(birth_date, death_date):
                continue
            if self._birth_death_parent_corroboration(birth_id, death_id) is None:
                continue
            gap = death_date.approx_day_number() - birth_date.approx_day_number()
            ranked.append((gap, int(candidate_id[1:]), candidate_id))
        if not ranked:
            return None
        ranked.sort()
        if len(ranked) > 1 and ranked[0][0] == ranked[1][0]:
            return None
        return ranked[0][2]

    def _withhold_death_register_grandparent_cell(
        self, birth_id: str, death_id: str, parent_ids: tuple[str, ...],
        changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold a death identity's contradicting parent cells before
        that identity folds into its birth record.

        The merge moves every edge of the death identity onto the survivor,
        so leaving these cells in place would hand the child extra recorded
        parents -- over ``MAX_PARENTS_PER_CHILD``, so the terminal grandmother
        gate (which decides on exactly two) would never see them and the
        export would pair a son with his mother. Two shapes reach here: the
        register's grandmother-as-mother cell (a parent of the shared father)
        and the M094/S04 origin-corroborated disjoint row (a death identity
        whose recorded parents belong to a different family entirely).
        INV-03 shape: ``withhold_relationship`` rejects the cell edge, keeps
        both Person nodes, and both carry the note (which the merge then
        moves onto the survivor)."""
        child = self._people.get(birth_id)
        if child is None:
            return
        shared_parents = set(self.parents_of(birth_id)) & set(
            self.parents_of(death_id)
        )
        for parent_id in parent_ids:
            parent = self._people.get(parent_id)
            if parent is None:
                continue
            is_grandparent_cell = any(
                parent_id in self.parents_of(shared_id)
                for shared_id in shared_parents
            )
            if is_grandparent_cell:
                note = (
                    "Family consistency pass withheld the parent-child edge from "
                    f"the death record of {child.display_name()} to "
                    f"{parent.display_name()}: the row's parent cell names the "
                    "child's grandparent (the father's own recorded parent), not "
                    "the child's parent -- verify against the source documents."
                )
                reason = "grandmother-as-mother"
            else:
                note = (
                    "Family consistency pass withheld the parent-child edge from "
                    f"the death record of {child.display_name()} to "
                    f"{parent.display_name()}: the death row's parent cell names "
                    "a different family than the birth record's recorded parents, "
                    "while the row's own stated origin (or its event place) "
                    "matches this child's recorded birth place -- the death is "
                    "this child's, the cell is not; verify against the source "
                    "documents."
                )
                reason = "death-row-origin-corroborated"
            removed = self.withhold_relationship(
                parent_id, death_id, "parent-child", note,
            )
            if not removed:
                continue
            death = self._people.get(death_id)
            self._record_consistency_change(
                changes, logger,
                action="withhold-edge",
                reason=reason,
                person_id=death_id,
                related_ids=(parent_id,),
                birth_year=child.birth_year,
                death_year=death.death_year if death is not None else None,
            )

    def _apply_parent_cell_sexes(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Apply each recorded parent-cell sex to its parent Person, filling
        only a still-unsexed parent (Fix 2/A'). Runs AFTER the parent-cell
        shift repair (sub-pass 5c): a cell the repair re-attributed already
        carries its corrected sex and is skipped, and a parent the repair
        deliberately left unsexed is skipped too because this only fills a
        gap, never overwrites or guesses. The same-sex co-parent guard that
        follows can then judge a pair that was previously two unsexed
        parents (the arbitrary HUSB/WIFE shape). Idempotent: claims are
        consumed here, so a second reconcile call finds none."""
        claims = self._parent_cell_sex_claims
        self._parent_cell_sex_claims = []
        for parent_id, sex, fact_source in claims:
            parent = self._people.get(parent_id)
            if parent is None or parent.sex is not None:
                continue
            self.merge_person_attrs(
                parent_id, sex=sex, fact_sources={"sex": fact_source},
            )
            self._record_consistency_change(
                changes, logger,
                action="apply-parent-cell-sex",
                reason="apply-parent-cell-sex",
                person_id=parent_id,
                birth_year=parent.birth_year,
                death_year=parent.death_year,
            )

    def _withhold_same_sex_parent_edges(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold the parent edge that leaves a child with two parents of
        one recorded sex (sub-pass 5c's terminal step).

        Sex is only ever set from an explicit row label (D-14), never guessed
        from a name, so a child recorded under two fathers (or two mothers)
        is almost certainly two different same-named people or a conflicting
        source row rather than a real couple -- exporting it would render a
        same-sex HUSB/WIFE pair.

        This cannot live at edge-add time (the M077 shape that was reverted):
        one parent whose cell was SHIFTED produces the same signature, and
        the repair can only recognise it from the complete pair another
        document states for the same child -- evidence that arrives after the
        edge was offered. Rejecting at add time therefore deleted a true
        parent before sub-pass 5c could see the pair, which defeated the
        repair and made the export depend on document arrival order.

        So the crawl records every stated edge, 5c moves a shifted cell to
        its correct role, and only a pair still same-sex afterwards is a
        conflict. INV-03 shape: ``withhold_relationship`` removes the later
        parent's edge(s), keeps both Person nodes, and notes the reason on
        both. The earlier parent in numeric-id (discovery) order keeps the
        child, which is the outcome the former add-time gate produced
        ("the second edge is rejected").

        Scope is exactly two recorded parents, because that is the pair the
        export puts in HUSB/WIFE and the only shape this pass may decide. A
        child with MORE parents is already over ``MAX_PARENTS_PER_CHILD``
        and leaves an identity question (two non-empty, disagreeing parent
        sets are two people, never one to collapse) — withholding one of
        those edges would turn a deliberate split into a mergeable pair, so
        it is left to the duplicate predicate. A parent with no recorded sex
        is missing data, not a conflict, and is never counted. Idempotent:
        the survivor leaves fewer than two same-sex parents behind.
        """
        # One index build for the whole pass: withhold_relationship bumps the
        # topology counter, so asking per child would rebuild the index after
        # every removal (D217).
        _, _, parents_by = self._family_index()
        for child_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if child_id not in self._people:
                continue
            child = self._people[child_id]
            parents = sorted(
                set(parents_by.get(child_id, ())),
                key=lambda pid: int(pid[1:]),
            )
            if len(parents) != 2:
                continue
            first = self._people.get(parents[0])
            second = self._people.get(parents[1])
            if (
                first is None or second is None
                or first.sex not in ("M", "F")
                or second.sex != first.sex
            ):
                continue
            reason = (
                f"child already has a parent recorded {second.sex}; a second "
                f"{second.sex} parent would make a same-sex parent pair -- almost "
                "certainly two different same-named people or a conflicting "
                "source row"
            )
            note = (
                "Family consistency pass withheld the parent-child edge to "
                f"{child.display_name()} from {second.display_name()}: {reason} "
                "-- verify against the source documents."
            )
            removed = self.withhold_relationship(
                second.id, child_id, "parent-child", note,
            )
            if removed:
                self._record_consistency_change(
                    changes, logger,
                    action="withhold-edge",
                    reason="same-sex-parent-pair",
                    person_id=child_id,
                    related_ids=(second.id,),
                    birth_year=child.birth_year,
                    death_year=second.death_year,
                )

    def _withhold_grandmother_mother_edges(
        self,
        variant_table: VariantTable,
        changes: list[FamilyConsistencyChange],
        logger: logging.Logger,
    ) -> None:
        """Withhold a "mother" edge that actually names the father's own
        recorded mother (the child's grandmother).

        The crawl-time register gate (``_register_mother_cell_resolution``
        rule 2) recognises this shape only when the father's parents are
        already recorded when the death row is resolved. A death register row
        visited BEFORE the father's family sheet therefore attaches the child
        to the grandmother as a second parent, and the export derives an
        inferred FAM pairing a son with his mother. This pass runs once after
        every document has merged, so the outcome no longer depends on which
        document the crawl happened to reach first.

        The signal is purely structural and name-keyed (INV-02): the child has
        exactly two recorded parents, one recorded-sex M (the father) and one
        recorded-sex F (the stated mother), and the mother's
        ``person_identity_key`` equals the identity key of one of the
        father's own recorded parents. The curated variant table is the only
        fold used, so a mother written under one spelling in the family sheet
        and another in the register resolves to the same woman while two
        genuinely different people never merge. A person of unrecorded sex, a
        child with fewer or more than two parents, and an unmatchable key
        (D-08) are all left untouched -- missing data is not a contradiction.

        INV-03 shape: ``withhold_relationship`` removes the mother->child
        edge, keeps both Person nodes, and appends the grandmother note to
        both. Idempotent: the survivor leaves fewer than two parents behind,
        so a second reconcile call finds nothing."""
        # One index build for the whole pass (the _withhold_same_sex_parent_edges
        # pattern): withhold_relationship bumps the topology counter, so asking
        # per child would rebuild the index after every removal (D217).
        _, _, parents_by = self._family_index()

        # Cache one identity key per person: the compare is asked once per
        # (child, father-parent) pair and the key itself is pure.
        key_cache: dict[str, PersonKey] = {}

        def identity_key(person_id: str) -> PersonKey | None:
            if person_id not in key_cache:
                person = self._people.get(person_id)
                if person is None:
                    return None
                key_cache[person_id] = person_identity_key(
                    person.primary_given, person.primary_surname,
                    variant_table,
                )
            return key_cache[person_id]

        for child_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if child_id not in self._people:
                continue
            child = self._people[child_id]
            parents = sorted(
                set(parents_by.get(child_id, ())),
                key=lambda pid: int(pid[1:]),
            )
            if len(parents) != 2:
                continue
            father = mother = None
            for parent_id in parents:
                parent = self._people.get(parent_id)
                if parent is None:
                    continue
                if parent.sex == "M":
                    father = parent
                elif parent.sex == "F":
                    mother = parent
            if father is None or mother is None:
                continue
            mother_key = identity_key(mother.id)
            if mother_key is None or not mother_key.is_matchable:
                continue
            matched_parent = None
            for grandparent_id in sorted(
                set(parents_by.get(father.id, ())),
                key=lambda pid: int(pid[1:]),
            ):
                grandparent_key = identity_key(grandparent_id)
                if (
                    grandparent_key is not None
                    and grandparent_key.is_matchable
                    and grandparent_key == mother_key
                ):
                    matched_parent = grandparent_id
                    break
            if matched_parent is None:
                continue
            reason = (
                f"the stated mother is {father.display_name()}'s recorded mother "
                "(the child's grandmother), not the child's mother"
            )
            note = (
                "Family consistency pass withheld the parent-child edge to "
                f"{child.display_name()} from {mother.display_name()}: {reason} "
                "-- verify against the source documents."
            )
            removed = self.withhold_relationship(
                mother.id, child_id, "parent-child", note,
            )
            if removed:
                self._record_consistency_change(
                    changes, logger,
                    action="withhold-edge",
                    reason="grandmother-as-mother",
                    person_id=child_id,
                    related_ids=(mother.id,),
                    birth_year=child.birth_year,
                    death_year=mother.death_year,
                )

    def _withhold_self_as_parent_child_edges(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold a parent-child edge whose two sides share one content id.

        A FAM whose parent and child carry the same ``person_stable_id``
        (identical name key and canonicalized vital content) states one
        person on both sides of a parent-child fact, and a person cannot be
        their own parent. The crawl splits the dateless same-named child
        onto its own node, but when no record states a distinguishing datum
        the two nodes' content ids stay byte-identical, so the export still
        renders a father and a child a consumer cannot tell apart (the
        measured father-as-own-child shape).

        This is a terminal pass (always run, no field rollback) exactly like
        the grandmother gate: the contradiction is structural and stated,
        not a repair choice. INV-03 shape: ``withhold_relationship`` removes
        the edge, keeps both Person nodes, and notes the reason on both. A
        parent and child whose content differs (the child states its own
        birth data) are never touched. Idempotent: the survivor leaves no
        same-content parent-child edge behind.
        """
        _, _, parents_by = self._family_index()
        for child_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if child_id not in self._people:
                continue
            child = self._people[child_id]
            child_content = self.person_stable_id(child)
            for parent_id in sorted(
                set(parents_by.get(child_id, ())),
                key=lambda pid: int(pid[1:]),
            ):
                parent = self._people.get(parent_id)
                if parent is None:
                    continue
                if self.person_stable_id(parent) != child_content:
                    continue
                reason = (
                    "parent and child share the same recorded content "
                    "(name and vital data) -- one person cannot be their own parent"
                )
                note = (
                    "Family consistency pass withheld the parent-child edge to "
                    f"{child.display_name()} from {parent.display_name()}: {reason} "
                    "-- verify against the source documents."
                )
                removed = self.withhold_relationship(
                    parent_id, child_id, "parent-child", note,
                )
                if removed:
                    self._record_consistency_change(
                        changes, logger,
                        action="withhold-edge",
                        reason="self-as-parent",
                        person_id=child_id,
                        related_ids=(parent_id,),
                        birth_year=child.birth_year,
                        death_year=parent.death_year,
                    )

    def _withhold_same_sex_spouse_edges(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold a spouse edge between two people of the same recorded sex.

        Sex is only ever set from an explicit row label (D-14), never guessed
        from a name, so a spouse pair carrying the same recorded sex is a
        mis-parsed source row or a wrongly merged same-named person --
        exporting it would render a same-sex HUSB/WIFE FAM. The crawl-time
        spouse guard cannot judge an edge a later document or a
        family-consistency repair created, so this terminal pass re-checks
        every spouse edge over the finished graph (always run, like the
        grandmother gate). INV-03 shape: the spouse edge and any recorded
        marriage between the pair are withheld, both people are kept, note
        on both. A pair with unrecorded or opposite sex is untouched.
        Idempotent: the survivor leaves no same-sex spouse edge behind.
        """
        for rel in list(self.relationships()):
            if rel.type != "spouse":
                continue
            person_a = self._people.get(rel.person_a)
            person_b = self._people.get(rel.person_b)
            if (
                person_a is None or person_b is None
                or person_a.sex not in ("M", "F")
                or person_b.sex != person_a.sex
            ):
                continue
            reason = (
                f"both spouses carry the same recorded sex ({person_a.sex}) "
                "-- one of them is very likely a mis-parsed source row or a "
                "wrongly merged same-named person"
            )
            note = (
                "Family consistency pass withheld the spouse edge to "
                f"{person_b.display_name()} from {person_a.display_name()}: "
                f"{reason}. Verify against the source documents."
            )
            for person in (person_a, person_b):
                if note not in person.notes:
                    person.notes.append(note)
            key = frozenset({person_a.id, person_b.id})
            self._marriages.pop(key, None)
            self._marriage_provenance.pop(key, None)
            self._marriage_version += 1
            self.withhold_relationship(
                person_a.id, person_b.id, "spouse", note,
            )
            self._record_consistency_change(
                changes, logger,
                action="withhold-edge",
                reason="same-sex-spouses",
                person_id=person_a.id,
                related_ids=(person_b.id,),
                birth_year=person_a.birth_year,
                death_year=person_b.death_year,
            )

    def _withhold_impossible_marriages(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold a recorded marriage whose stated year precedes one
        spouse's recorded birth year by more than the plausible minimum
        marriage age.

        The record-time marriage gate (``sanity.check_marriage``) can only
        judge a union whose spouses already carry birth data when the
        marriage row is applied; a husband's birth year often arrives later,
        from a different document, and then the recorded union silently
        stays impossible -- the measured marriage register shape, where a
        same-named groom born in 1906 kept the 1892 marriage of a different
        same-named man. This terminal pass re-runs the arithmetic over the
        finished graph: a union whose stated year falls before
        ``birth + MIN_MARRIAGE_AGE_YEARS`` for either spouse cannot be that
        spouse's, so both the marriage record and the spouse edge are
        withheld (INV-03 shape: the facts are rejected, both people are
        kept) with a reviewable note on both -- never a guess about which
        same-named person the union really belongs to (INV-02).

        A union whose spouses state no birth year, or whose age at marriage
        is plausible, is untouched. Idempotent: the survivor leaves no
        impossible marriage behind.
        """
        for person_a, person_b, year, _place, _sources in self.recorded_marriages():
            marriage_year = _extract_year(year)
            if marriage_year is None:
                continue
            for person_id, other_id in ((person_a, person_b), (person_b, person_a)):
                person = self._people.get(person_id)
                if person is None:
                    continue
                birth_year = _extract_year(person.birth_year)
                if birth_year is None:
                    continue
                if marriage_year >= birth_year + MIN_MARRIAGE_AGE_YEARS:
                    continue
                other = self._people.get(other_id)
                reason = (
                    f"the stated marriage year {marriage_year} precedes "
                    f"{person.display_name()}'s recorded birth year "
                    f"{birth_year} by more than the plausible minimum "
                    f"marriage age ({MIN_MARRIAGE_AGE_YEARS}y), so the union "
                    "cannot be this person's"
                )
                note = (
                    "Family consistency pass withheld the recorded marriage "
                    f"(year {marriage_year}) between {person.display_name()} and "
                    f"{other.display_name() if other else other_id}: {reason} -- "
                    "verify which same-named person the union belongs to "
                    "against the source documents."
                )
                for recipient in (person, other):
                    if recipient is not None and note not in recipient.notes:
                        recipient.notes.append(note)
                key = frozenset({person_id, other_id})
                self._marriages.pop(key, None)
                self._marriage_provenance.pop(key, None)
                # The marriage-year projection is memoized on this counter
                # (M073/S02); a removal is a store mutation like any other.
                self._marriage_version += 1
                self.withhold_relationship(
                    person_id, other_id, "spouse", note,
                )
                self._record_consistency_change(
                    changes, logger,
                    action="withhold-marriage",
                    reason="marriage-before-birth",
                    person_id=person_id,
                    related_ids=(other_id,),
                    birth_year=person.birth_year,
                    death_year=other.death_year if other else None,
                )
                break

    def _child_born_after(self, person_id: str, year: int) -> bool:
        """Does person have a dated child born after ``year``? Used by the
        d./m. same-date retraction to corroborate the 'married' reading (the
        person lived to have children after the marriage date)."""
        for child_id in self.children_of(person_id):
            child_birth = _extract_year(self._people[child_id].birth_year)
            if child_birth is not None and child_birth > year:
                return True
        return False

    def _retract_same_date_death_as_marriage(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold a death whose full date equals a recorded marriage date
        on the same person (M091: the d./m. transcription error).

        One grandparent row transcribed as "d. 7 Jan 1910" in one sheet and
        "m. 7 Jan 1910" in another states the SAME date as both a death and a
        marriage. A person cannot die and marry on one day, so one reading is a
        transcription error, and the marriage is the reading the person's own
        children corroborate (born after it). The death is withheld; the
        deferred parent-child claims restore in the next sub-pass.

        Narrow by construction: only a single-statement death whose FULL date
        (year + month + day) equals a recorded marriage's full date. A
        year-only (or year+month) overlap is ordinary source noise, never a
        transcription error, and a death restated by a second document is a
        corroborated fact this pass must not outvote (mirroring M081/S03)."""
        marriage_years: dict[str, list[str]] = {}
        for a_id, b_id, year, _place, _sources in self.recorded_marriages():
            if year:
                marriage_years.setdefault(a_id, []).append(year)
                marriage_years.setdefault(b_id, []).append(year)
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            person = self._people[person_id]
            death = parse_date(person.death_year)
            if death is None or death.day is None:
                continue
            if len(person.statements_for("death_year")) != 1:
                continue
            for marriage_year in marriage_years.get(person_id, ()):
                marriage = parse_date(marriage_year)
                if marriage is None or marriage.day is None:
                    continue
                if (
                    death.year == marriage.year
                    and death.month == marriage.month
                    and death.day == marriage.day
                ):
                    # Only withhold when a dated child is born AFTER the
                    # marriage date -- that corroborates the "married"
                    # reading over the "died" one. No such child leaves the
                    # d./m. same-date ambiguity for a human.
                    if not self._child_born_after(person_id, marriage.year):
                        continue
                    withheld_year = self._withhold_death_facts(person_id)
                    if withheld_year is None:
                        continue
                    note = (
                        "Family consistency pass withheld this person's stated "
                        f"death ({withheld_year}): the same full date is recorded "
                        "as a marriage on this person, so the death is a d./m. "
                        "transcription error -- verify against the source "
                        "documents."
                    )
                    if note not in person.notes:
                        person.notes.append(note)
                    self._record_consistency_change(
                        changes, logger,
                        action="withhold-death",
                        reason="same-date-as-marriage",
                        person_id=person_id,
                        related_ids=(),
                        death_year=withheld_year,
                    )
                    break

    def _retract_death_contradicted_by_family(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold a lone stated death that the person's own dated children
        prove false (M081/S03).

        The measured corpus shape: one death-register row states the
        father's death in 1864, while nine children born 1865-1881 cite the
        birth registers that name him as their father. ``check_parent_child``
        then rejects each child edge ("parent died N years before child's
        birth"), which fragments the family: the children export on a
        husbandless FAM and the stated marriage on another -- and the edge
        withhold acts on the wrong side of the contradiction, because the
        DEATH is the fact that cannot be true.

        The check is deliberately narrow, so an ordinary misassigned child or
        a single mistyped date still takes the existing edge withhold:

        * the death is ONE statement -- a second document restating the same
          year corroborates it, and a number of children cannot outvote a
          corroborated death (matching ``_stated_death_years``'s
          silence-not-contradiction rule);
        * at least TWO children are dated beyond the one-year posthumous
          allowance, and each edge is otherwise chronologically plausible
          (the only ``check_parent_child`` failure is the death arm, never a
          birth gap);
        * those children's winning birth statements cite at least TWO
          distinct documents, none of them the death's own document -- the
          contradiction is independently corroborated rather than one
          register disagreeing with itself.

        When it fires, the death facts are withheld
        (``_withhold_death_facts``, the same INV-03 shape: reject the fact,
        keep the person) and the edges stay. Deterministic and
        order-independent: it reads the final graph, iterates ids in numeric
        order, and each parent is judged from its own children, so no earlier
        withhold in the same pass can flip the decision."""
        _, children_by, _ = self._family_index()
        posthumous = MAX_POSTHUMOUS_BIRTH_YEARS
        for parent_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if parent_id not in self._people:
                continue
            parent = self._people[parent_id]
            death = parse_date(parent.death_year)
            if death is None:
                continue
            death_statements = parent.statements_for("death_year")
            if len(death_statements) != 1:
                continue
            death_document = death_statements[0].document_url
            contradicting: list[tuple[str, str]] = []
            child_ids = set(children_by.get(parent_id, ()))
            for child_id in sorted(
                child_ids,
                key=lambda pid: int(pid[1:]),
            ):
                child = self._people.get(child_id)
                if child is None:
                    continue
                violation = check_parent_child(parent, child)
                if (
                    violation is None
                    or "before child's birth" not in violation.reason
                ):
                    continue
                child_birth = parse_date(child.birth_year)
                if (
                    child_birth is None
                    or child_birth.year - death.year <= posthumous
                ):
                    continue
                winner = child.winner_statement("birth_year")
                if winner is None or not winner.document_url:
                    continue
                contradicting.append((child_id, winner.document_url))
            if len(contradicting) < 2:
                continue
            independent = {
                url for _, url in contradicting if url != death_document
            }
            if len(independent) < 2:
                continue
            withheld_year = self._withhold_death_facts(parent_id)
            if withheld_year is None:  # defensive: the parse above succeeded
                continue
            note = (
                "Family consistency pass withheld this person's stated death "
                f"({withheld_year}): {len(contradicting)} dated children are "
                "each recorded by a different document after that year, so "
                "the death cannot be this person's -- verify against the "
                "source documents."
            )
            if note not in parent.notes:
                parent.notes.append(note)
            self._record_consistency_change(
                changes, logger,
                action="withhold-death",
                reason="contradicted-by-dated-children",
                person_id=parent_id,
                related_ids=tuple(child_id for child_id, _ in contradicting),
                birth_year=parent.birth_year,
                death_year=withheld_year,
            )

    def _birth_after_children_contradiction(
        self, parent_id: str,
    ) -> list[tuple[str, str]]:
        """The children whose dated births make this parent's stated birth
        impossible, with the document each birth statement cites.

        The shared predicate of the M097/S05/T02 retraction and the T03
        death-before-birth guard: both must agree on WHICH side of the
        contradiction is impossible. Returns ``[]`` unless the birth is ONE
        statement, at least two children are dated strictly before it, and
        those children's winning birth statements cite at least two distinct
        documents other than the birth's own -- the corroboration doctrine
        ``_retract_death_contradicted_by_family`` already applies. Read-only.
        """
        parent = self._people.get(parent_id)
        if parent is None or parse_date(parent.birth_year) is None:
            return []
        birth_statements = parent.statements_for("birth_year")
        if len(birth_statements) != 1:
            return []
        birth_document = birth_statements[0].document_url
        children_by = self._family_index()[1]
        child_ids = sorted(
            (
                child_id
                for child_id in children_by.get(parent_id, ())
                if child_id in self._people
                and self._people[child_id] is not parent
            ),
            key=lambda pid: int(pid[1:]),
        )
        if len(child_ids) < 2:
            return []
        if check_birth_after_children(
            parent,
            [self._people[child_id].birth_year for child_id in child_ids],
        ) is None:
            return []
        contradicting: list[tuple[str, str]] = []
        for child_id in child_ids:
            child = self._people[child_id]
            winner = child.winner_statement("birth_year")
            if winner is None or not winner.document_url:
                continue
            contradicting.append((child_id, winner.document_url))
        if len(contradicting) < 2:
            return []
        independent = {
            url for _, url in contradicting if url != birth_document
        }
        if len(independent) < 2:
            return []
        return contradicting

    def _retract_birth_contradicted_by_children(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Withhold a stated birth that the person's own dated children prove
        false (M097/S05/T02).

        The mirror image of ``_retract_death_contradicted_by_family``: there
        the DEATH is the fact the family contradicts, here it is the BIRTH.
        The measured shape is a garbage birth year -- a cell misaligned onto
        the wrong person, or a year belonging to another generation -- while
        the children's own rows agree with each other:

            father birth 1950, recorded children born 1900 and 1910

        ``check_parent_child`` then rejects every child edge ("birth-year gap
        of -50y is below the plausible minimum"), so sub-pass 11 fragments the
        family and the export still carries an impossible ``BIRT 1950``. The
        edge withhold acts on the wrong side of the contradiction: the birth
        is the fact that cannot be true, so it is withheld here (INV-03:
        reject the fact, keep the person and the correct edges).

        Deliberately narrow, so an ordinary too-small age gap or a single
        mistyped child year keeps the existing edge withhold:

        * the birth is ONE statement -- a second document restating it
          corroborates it, and children cannot outvote a corroborated birth
          (matching ``_retract_death_contradicted_by_family`` and
          ``_stated_death_years``'s silence-not-contradiction rule);
        * ``sanity.check_birth_after_children`` fires: every dated child's
          birth year is strictly EARLIER than the person's stated birth year
          (the shared flag, so the review flag and this withhold can never
          disagree);
        * at least TWO children are dated before it, and their winning birth
          statements cite at least TWO distinct documents, none of them the
          birth's own document -- the contradiction is independently
          corroborated rather than one register disagreeing with itself.

        When it fires, the birth facts are withheld (``_withhold_birth_facts``)
        and the child edges stay. It also runs before the deferred-claim
        restore, so a parent-child claim the crawl refused on a death arm is
        judged against the corrected person; a claim the crawl refused on its
        own too-small birth gap was never deferred (``crawl.py`` keeps only
        the "before child's birth" refusals), which is why the edges this
        pass can save are the ones already on the graph.
        Deterministic and order-independent: it reads the final graph,
        iterates ids in numeric order, and each parent is judged from its own
        children, so no earlier withhold in the same pass can flip the
        decision. Idempotent: the survivor holds no birth, so a second call
        finds nothing. The whole pass is the S05 field rollback's subject
        (``impossible_fact_withholding``): with it False the pre-M097 edge
        withhold is restored exactly.

        T03 shares ``_birth_after_children_contradiction`` with the
        death-before-birth withhold: a death followed by a birth these same
        children prove false is kept, because the BIRTH is the impossible
        side. Whichever pass reaches the contradiction first, the birth is
        the fact that is rejected."""
        if not self.impossible_fact_withholding:
            return
        for parent_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            if parent_id not in self._people:
                continue
            parent = self._people[parent_id]
            contradicting = self._birth_after_children_contradiction(parent_id)
            if not contradicting:
                continue
            withheld_year = self._withhold_birth_facts(parent_id)
            if withheld_year is None:  # defensive: the parse above succeeded
                continue
            note = (
                "Family consistency pass withheld this person's stated birth "
                f"({withheld_year}): {len(contradicting)} dated children are "
                "each recorded before that year, so the birth cannot be this "
                "person's -- verify against the source documents."
            )
            if note not in parent.notes:
                parent.notes.append(note)
            self._record_consistency_change(
                changes, logger,
                action="withhold-birth",
                reason="birth-after-children",
                person_id=parent_id,
                related_ids=tuple(child_id for child_id, _ in contradicting),
                birth_year=withheld_year,
            )

    def _restore_deferred_parent_child_claims(
        self, changes: list[FamilyConsistencyChange], logger: logging.Logger,
    ) -> None:
        """Re-add a parent-child claim the crawl refused on the parent's
        now-retracted (or contested) death (M081/S03).

        The crawl gate refuses an edge as soon as the parent's currently
        recorded death precedes the child's birth, so the answer depends on
        document order. This pass asks the same question once, on the final
        graph, after ``_retract_death_contradicted_by_family`` has removed a
        lone death that the person's own dated children prove false, and
        after the S02 contested-death rule has decided that a
        multiply-stated death is not a contradiction. An edge whose parent
        still carries an uncontested early death stays refused, with its
        INV-03 note; a structurally impossible edge (a cycle, a third
        parent) stays refused too, because that is not a death-order
        question.

        Claims are consumed whether restored or not, so a second reconcile
        call finds none and returns ``[]``."""
        if not self._deferred_parent_child_claims:
            return
        claims = self._deferred_parent_child_claims
        self._deferred_parent_child_claims = []
        for claim in claims:
            rel = claim.relationship
            parent = self._people.get(rel.person_a)
            child = self._people.get(rel.person_b)
            if parent is None or child is None or parent is child:
                continue
            violation = check_parent_child(parent, child)
            if violation is not None:
                if not (
                    "before child's birth" in violation.reason
                    and _contested_death_could_spare_child(parent, child)
                ):
                    continue
            structural = self.check_structural_integrity(
                rel.person_a, rel.person_b, "parent-child",
            )
            if structural is not None:
                continue
            self.add_relationship(rel)
            if claim.note in child.notes:
                child.notes.remove(claim.note)
            self._record_consistency_change(
                changes, logger,
                action="restore-edge",
                reason="deferred-parent-death",
                person_id=rel.person_b,
                related_ids=(rel.person_a,),
                birth_year=child.birth_year,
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
        was first added.

        M060/S06 adds one arithmetic case ``check_parent_child`` cannot see,
        because it needs a birth year on both sides and the measured shape has
        none on the parent: an adult fragment whose other children are dated
        decades after a same-named "child" was born. The parent's own dated
        children state when it could bear children, and one person cannot be
        the parent of both this child and that family
        (``_child_predates_parent_family``). The edge is rejected, both people
        kept -- the Michael shape, where a 1926 death row attached a b.1799
        adult as the son of a woman whose children were born in the 1880s.

        M081/S02 narrows the death-versus-birth arm: when the parent's own
        statements record two or more DISTINCT death years, the derived
        ``death_year`` is whichever contested value won the merge, so the
        edge is not rejected on it unless every stated death year precedes
        the child's birth (``_contested_death_could_spare_child``). A
        contest that cannot flip the verdict is not a contest for this
        child: an edge whose parent's every stated death year is too early
        is withheld exactly like an uncontested early death. Missing or
        disagreeing data is not a contradiction -- the same silence rule
        the grandmother gate follows. The birth-gap arms and a self-edge are
        unaffected: their arithmetic does not rest on the death winner."""
        seen: set[tuple[str, str]] = set()
        # One index build for the whole pass: withhold_relationship bumps the
        # topology counter, so asking per edge would rebuild it per removal.
        _, children_by, _parents_by = self._family_index()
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
            if violation is not None:
                reason = violation.reason
                reason_code = "parent-death-before-child-birth"
                if (
                    parent_id != child_id
                    and "before child's birth" in reason
                    and _contested_death_could_spare_child(parent, child)
                ):
                    # The arithmetic rests on whichever contested death year
                    # won the merge, so rejecting the edge on it would make
                    # the export depend on that arbitrary winner. The guard
                    # only declines when the contest could actually flip the
                    # verdict -- at least one stated death year leaves the
                    # child non-posthumous. When every stated year precedes
                    # the child's birth, the edge is impossible under every
                    # reading and is withheld like an uncontested early death.
                    continue
            elif parent_id == child_id:
                reason = "person is their own parent"
                reason_code = "parent-death-before-child-birth"
            else:
                reason = self._child_predates_parent_family(
                    parent_id, child_id, children_by,
                )
                if reason is None:
                    continue
                reason_code = "child-predates-parent-family"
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
                    reason=reason_code,
                    person_id=child_id,
                    related_ids=(parent_id,),
                    birth_year=child.birth_year,
                    death_year=parent.death_year,
                )

    def _child_predates_parent_family(
        self, parent_id: str, child_id: str,
        children_by: dict[str, list[str]] | None = None,
    ) -> str | None:
        """The stated-birth contradiction that rejects a parent-child edge the
        ordinary checks cannot judge, or ``None`` when there is no evidence.

        ``check_parent_child`` compares the two people's own dates and needs a
        birth year on both. The measured Michael shape has none on the parent:
        an adult fragment with dated children (born 1881-1892 in the corpus
        shape) and a same-named "child" born 1799, attached from a 1926 death
        row that belongs to a different same-named man. The parent's OTHER
        children's birth years bound where the parent's own birth can fall --
        a parent of a child born in 1881 cannot be born before
        ``1881 - MAX_*_CHILD_GAP_YEARS`` -- while being this child's parent
        requires a birth on or before ``child_birth - MIN_PARENT_CHILD_GAP_YEARS``.
        When the second falls before the first, one person cannot be both
        parents and the edge is rejected.

        Only other CHILDREN's dates are used: a marriage year is a union
        date that can legitimately sit decades after its children (a later
        remarriage record), so it is not a statement about the parent's birth.
        Only the same sex-specific maximum ``sanity`` uses is applied (a
        missing sex takes the looser father bound). Any missing date is
        silence: no child birth, or no other dated child, returns ``None``.
        """
        parent = self._people[parent_id]
        child = self._people[child_id]
        child_birth = _extract_year(child.birth_year)
        if child_birth is None:
            return None
        if children_by is None:
            children_by = self._family_index()[1]
        sibling_years = [
            year
            for sibling_id in children_by.get(parent_id, ())
            if sibling_id != child_id
            and (year := _extract_year(self._people[sibling_id].birth_year))
            is not None
        ]
        if not sibling_years:
            return None
        max_gap = (
            MAX_MOTHER_CHILD_GAP_YEARS if parent.sex == "F"
            else MAX_FATHER_CHILD_GAP_YEARS
        )
        latest_family = max(sibling_years)
        birth_floor = latest_family - max_gap
        latest_possible_parent_birth = child_birth - MIN_PARENT_CHILD_GAP_YEARS
        if birth_floor <= latest_possible_parent_birth:
            return None
        return (
            f"this child's stated birth ({child_birth}) predates the parent's "
            f"other recorded children (from {latest_family}) by more than the "
            f"plausible maximum ({max_gap}y), so one person cannot be the "
            f"parent of both"
        )

    def flag_multiple_spouses(self) -> int:
        """Add a stable 'Linked to N spouses (names) -- verify ...' note
        to every person still linked to >=2 spouses, and return how many
        people were flagged.

        After split_fused_spouses has separated the conflicting clusters,
        a person with >=2 remaining spouses is the *legitimate* remarriage
        case -- one real person who married more than once (or a person
        whose spouses all carry no birth year, so no conflict was
        detectable). That person is not split, but the human reviewer
        must still see that multiple spouses exist and judge them, which
        this note makes visible in every export. The note is deduped by
        the 'Linked to ' prefix, so a re-run replaces the old note rather
        than stacking a second one (idempotent).

        M073/S02: the count is returned from THIS loop instead of the caller
        walking every person a second time for the summary line. The spouse
        lists come from the shared family index, so the whole pass is one
        index build plus O(people + edges) -- the old shape asked a
        full-scan ``spouses_of`` per person here and then again in the
        caller."""
        flagged = 0
        for person_id in sorted(self._people, key=lambda pid: int(pid[1:])):
            spouse_ids = self.spouses_of(person_id)
            if len(spouse_ids) < 2:
                continue
            flagged += 1
            names = sorted(self._people[s].display_name() for s in spouse_ids)
            note = (
                f"Linked to {len(spouse_ids)} spouses ({', '.join(names)}) -- verify "
                "these are distinct marriages of one person, not two same-named people "
                "fused into one."
            )
            person = self._people[person_id]
            person.notes = [n for n in person.notes if not n.startswith("Linked to ")]
            person.notes.append(note)
        return flagged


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


def _spouse_year_positively_agrees_with(
    spouse_year: str | None, candidate_year: str | None,
) -> bool:
    """Does a foreign spouse's stated birth year agree with a candidate
    same-named descendant's stated birth year?

    Positive agreement means both sides state a year and they sit within
    CONFLICTING_YEAR_GAP_THRESHOLD of each other -- a plausible spousal
    generation gap, the same tolerance the fused-spouse clustering uses.
    Missing or unparseable data on either side is silence, never agreement
    (an absence of evidence must never become a re-attribution), and a
    stated disagreement is not agreement. This predicate is only half the
    gate: the caller additionally requires the candidate to be the UNIQUE
    same-named descendant that agrees, and requires the spouse year to
    CONFLICT with the current identity's own year -- so a name match plus
    tolerance can never move an edge on its own (INV-02)."""
    spouse_y = _extract_year(spouse_year)
    candidate_y = _extract_year(candidate_year)
    if spouse_y is None or candidate_y is None:
        return False
    return abs(spouse_y - candidate_y) <= CONFLICTING_YEAR_GAP_THRESHOLD


def _same_identity_name(
    first: Person, second: Person, variant_table: VariantTable | None,
) -> bool:
    """Are two people recorded under the same canonical name key?

    With a variant table the key is the identity machinery's own
    ``person_identity_key`` (normalization plus the curated, hand-reviewed
    surname/given-name groups -- an INV-02-sanctioned route, never a
    similarity measure). Without one it is ``normalize_name`` equality on
    both parts. Either way a name missing a part is never matchable, exactly
    like the identity index (D-08)."""
    if variant_table is not None:
        first_key = person_identity_key(
            first.primary_given, first.primary_surname, variant_table,
        )
        second_key = person_identity_key(
            second.primary_given, second.primary_surname, variant_table,
        )
    else:
        first_key = PersonKey(
            given=normalize_name(first.primary_given),
            surname=normalize_name(first.primary_surname),
        )
        second_key = PersonKey(
            given=normalize_name(second.primary_given),
            surname=normalize_name(second.primary_surname),
        )
    return first_key.is_matchable and first_key == second_key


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
