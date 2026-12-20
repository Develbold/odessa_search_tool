"""Date, lifespan and vital-fact agreement checks the person graph merges and splits on."""

from __future__ import annotations

from typing import TYPE_CHECKING
import re

from .models import DeathContext, Person
from .normalization import (
    VariantTable,
    canonical_place,
    normalize_display_casing,
    normalize_name,
    normalize_place,
    person_identity_key,
)
from .sanity import MAX_POSTHUMOUS_BIRTH_YEARS, parse_date

if TYPE_CHECKING:
    from .graph import PersonGraph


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


_YEAR_RE = re.compile(r"(\d{3,4})")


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
