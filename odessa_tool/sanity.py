"""Chronological plausibility checks applied while walking the crawl
tree, before a candidate relationship is linked into the graph.

These catch the two dominant failure modes of pulling relatives out of
noisy real-world tables: a name-variant match collided two distinct
same-named people who aren't actually related, or a mis-parsed/
misaligned table row attached the wrong date to a person. Every check
here only fires when it has enough data to be positive something is
wrong (missing dates never trigger a violation) -- absence of evidence
is not evidence of absence, so an unlinkable candidate is a deliberate,
data-backed call, not a guess.

Callers decide what a violation means: crawl.py uses these to skip
linking a relationship and stop walking that person's branch, without
dropping the person themselves from the graph.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from .models import Person
from .months import MONTH_NUMBERS, MONTH_TOKEN_RE

MIN_PARENT_CHILD_GAP_YEARS = 12
# Upper bounds on the parent/child birth-year gap, split by the parent's
# sex because one sex-blind number can't do both jobs: anything loose
# enough for a father is far past what a mother could manage, and the
# maternal case is the one worth catching -- a skipped generation (a
# grandmother recorded as the mother) typically shows up as a ~45-60y
# gap, which no single number that also has to accommodate late
# fatherhood would ever flag. Both figures are biological plausibility
# limits, not thresholds tuned against an observed failure in this
# corpus.
MAX_MOTHER_CHILD_GAP_YEARS = 52
MAX_FATHER_CHILD_GAP_YEARS = 75
MAX_POSTHUMOUS_BIRTH_YEARS = 1
MAX_LIFESPAN_YEARS = 110
MIN_MARRIAGE_AGE_YEARS = 12
MIN_SIBLING_GAP_DAYS = 270  # ~9 months; only enforced when a full day+month+year is known for both
# A parent's recorded marriage to the child's other recorded parent may begin
# this many years after the child's birth before the edge is treated as a
# contradiction. One year absorbs the ordinary "married after the first child"
# shape and date-resolution noise; a larger gap, TOGETHER WITH an earlier
# marriage of the same parent that could account for the birth, is the
# same-name-across-marriages reconstruction (M042/S05, B1) rather than a
# pre-marital birth.
MAX_MARRIAGE_AFTER_CHILD_BIRTH_YEARS = 1

_MONTH_NUMBERS = MONTH_NUMBERS
_DATE_FIELD_RE = re.compile(
    rf"^(?:(?P<day>\d{{1,2}})\s+)?(?:(?P<month>{MONTH_TOKEN_RE})\.?\s+)?(?P<year>\d{{3,4}})$"
)


@dataclass(frozen=True)
class PartialDate:
    year: int
    month: int | None = None
    day: int | None = None

    def approx_day_number(self) -> int:
        """A day-resolution figure good enough for *gap* comparisons
        between two dates -- not calendar-accurate. A missing month/day
        defaults to mid-year/mid-month so the unknown component doesn't
        bias the comparison in either direction."""
        return self.year * 365 + ((self.month or 7) - 1) * 30 + (self.day or 15)


def parse_date(raw: str | None) -> PartialDate | None:
    if not raw:
        return None
    m = _DATE_FIELD_RE.match(raw.strip())
    if not m:
        return None
    month = None
    if m.group("month"):
        token = m.group("month").rstrip(".").lower()
        month = _MONTH_NUMBERS.get(token) or _MONTH_NUMBERS.get(token[:3])
        if month is None:
            return None
    return PartialDate(
        year=int(m.group("year")),
        month=month,
        day=int(m.group("day")) if m.group("day") else None,
    )


@dataclass
class SanityViolation:
    reason: str
    # Optional machine-readable tag for callers that need to tell two
    # violations of the same check apart (M047/S01). ``None`` -- the
    # default -- keeps every existing positional ``SanityViolation("reason")``
    # construction working and means "no distinguished kind"; only
    # ``check_marriage`` tags its two returns.
    kind: str | None = None


MARRIAGE_TOO_YOUNG = "marriage_too_young"
MARRIAGE_AFTER_DEATH = "marriage_after_death"


def death_date_precedes_birth_date(
    birth_value: str | None, death_value: str | None,
) -> bool:
    """Does one person's stated death DATE precede their stated birth DATE?

    The full-resolution companion of the identity split signal
    (``graph._death_precedes_birth``, year-only): a death on 2 Jan 1907
    before a birth on 14 Dec 1907 is one impossible life even though both
    years read 1907, and a year-only comparison cannot see it. This is the
    predicate the lifespan check flags with and the terminal withhold pass
    rejects the death fact on (INV-03: reject the fact, keep the person).

    Deliberately positive-evidence-only, exactly like the rest of this
    module:

    * Both sides must parse. A missing or unparseable value is silence, not
      an impossibility.
    * Differing years: the year order alone decides (a missing month/day
      cannot change it).
    * Same year: both sides must state a MONTH, and the earlier month
      decides. Month precision is positive evidence -- January cannot follow
      December inside one life -- so the day is not required at that
      resolution.
    * Same month: both sides must then state a DAY, and the earlier day
      decides.
    * Equal dates never fire: a death on the birth date is unusual source
      noise, not a physical impossibility (the year-level signal keeps the
      same strict ``<``).
    """
    birth = parse_date(birth_value)
    death = parse_date(death_value)
    if birth is None or death is None:
        return False
    if death.year != birth.year:
        return death.year < birth.year
    if birth.month is None or death.month is None:
        return False
    if death.month != birth.month:
        return death.month < birth.month
    if birth.day is None or death.day is None:
        return False
    return death.day < birth.day


def birth_after_children(
    birth_value: str | None, child_birth_values: Iterable[str | None],
) -> bool:
    """Does one person's stated birth follow EVERY recorded child's birth?

    The mirror image of :func:`death_date_precedes_birth_date`, applied to
    the other side of the same contradiction: a parent cannot be born after
    the children they bore. The measured shape is a garbage birth year -- a
    cell misaligned onto the wrong person, or a year belonging to another
    generation -- while the children's own rows agree with each other:

        father birth 1950, recorded children born 1900 and 1910

    Under that stated birth every child edge is impossible, so the existing
    chronological pass rejects the EDGES and keeps the birth. This predicate
    is what lets the graph reject the fact instead (INV-03: reject the fact,
    keep the person and the correct edges).

    Deliberately positive-evidence-only, exactly like the rest of this
    module:

    * The stated birth must parse; a missing or unparseable value is
      silence, never an impossibility.
    * Unparseable child births are skipped, never guessed -- absence of
      evidence is not evidence of absence.
    * At least one child must be dated, and EVERY dated child must state a
      birth year strictly earlier than the person's. One child born after
      the stated birth is consistent with it, so the children do not all
      contradict the birth and nothing fires.
    * An equal year never fires: equal years are ordinary year-precision
      noise in one row, while a gap of zero to
      ``MIN_PARENT_CHILD_GAP_YEARS`` is already the chronological edge
      check's own too-small-gap arm. Only a birth LATER than the child is
      impossible under every reading, which is the class this owns.
    """
    birth = parse_date(birth_value)
    if birth is None:
        return False
    child_years = [
        child.year for value in child_birth_values
        if (child := parse_date(value)) is not None
    ]
    if not child_years:
        return False
    return all(year < birth.year for year in child_years)


def check_birth_after_children(
    person: Person, child_birth_values: Iterable[str | None],
) -> SanityViolation | None:
    """Flag a stated birth that follows every recorded child's birth.

    Shares :func:`birth_after_children` with the graph's withhold pass, so
    the review flag and the export decision can never disagree. There is no
    relationship to unlink here -- the person keeps their node, and the
    caller decides whether the fact or the edge is the wrong side."""
    # Materialise once: the predicate consumes the sequence, and a caller
    # may hand over a one-shot iterator.
    values = list(child_birth_values)
    if not birth_after_children(person.birth_year, values):
        return None
    birth = parse_date(person.birth_year)
    child_years = [
        child.year for value in values
        if (child := parse_date(value)) is not None
    ]
    latest = max(child_years)
    return SanityViolation(
        f"stated birth year {birth.year} follows the recorded birth years of "
        f"{len(child_years)} child(ren) (latest {latest}), so the stated birth "
        "cannot be this person's"
    )


def check_lifespan(person: Person) -> SanityViolation | None:
    """A person's own birth/death should be internally consistent.
    There's no relationship to unlink here -- callers should attach this
    as a note on the person rather than skip anything."""
    birth = parse_date(person.birth_year)
    death = parse_date(person.death_year)
    if not birth or not death:
        return None
    if death_date_precedes_birth_date(person.birth_year, person.death_year):
        if death.year != birth.year:
            return SanityViolation(f"death year {death.year} precedes birth year {birth.year}")
        # Same year: only the month/day order can show the impossibility, so
        # the reason names the stated dates rather than two equal years.
        return SanityViolation(
            f"death date ({person.death_year}) precedes birth date "
            f"({person.birth_year}) within the same year"
        )
    if death.year - birth.year > MAX_LIFESPAN_YEARS:
        return SanityViolation(
            f"lifespan of {death.year - birth.year} years exceeds plausible maximum ({MAX_LIFESPAN_YEARS})"
        )
    return None


def _max_parent_child_gap_years(parent: Person) -> int:
    """The widest birth-year gap that's still plausible for this parent.

    ``Person.sex`` is only ever set from an explicit structured
    ``husband:``/``wife:``/``father:``/``mother:`` row label on a family
    group sheet -- it is never guessed from a given name -- so ``"F"`` is
    positive evidence that the tighter maternal bound is the right one.
    An unrecorded sex gets the looser paternal bound instead: without
    evidence of which limit applies, the only gap we can be positive
    about is one neither sex could have produced."""
    if parent.sex == "F":
        return MAX_MOTHER_CHILD_GAP_YEARS
    return MAX_FATHER_CHILD_GAP_YEARS


def check_parent_child_birth_data(
    parent: Person, child_birth_year: str | None,
) -> SanityViolation | None:
    """The birth/death gap checks of :func:`check_parent_child` against a
    child whose Person has not been minted yet -- e.g. a register row's
    NAME cell, which is only a name plus birth data at derivation time.
    Sharing this body keeps the register parent-couple spouse guard (M046)
    and the ordinary parent-child edge check on exactly the same rule."""
    parent_birth = parse_date(parent.birth_year)
    child_birth = parse_date(child_birth_year)
    if parent_birth and child_birth:
        gap_years = child_birth.year - parent_birth.year
        if gap_years < MIN_PARENT_CHILD_GAP_YEARS:
            return SanityViolation(
                f"parent/child birth-year gap of {gap_years}y is below the plausible minimum "
                f"({MIN_PARENT_CHILD_GAP_YEARS}y)"
            )
        max_gap_years = _max_parent_child_gap_years(parent)
        if gap_years > max_gap_years:
            return SanityViolation(
                f"parent/child birth-year gap of {gap_years}y exceeds the plausible maximum "
                f"({max_gap_years}y) -- likely a generation was skipped (e.g. a grandparent "
                "recorded as the parent) or a same-named-child row with no birth data of its "
                "own was merged into the wrong same-named identity"
            )

    parent_death = parse_date(parent.death_year)
    if parent_death and child_birth:
        gap_years = child_birth.year - parent_death.year
        if gap_years > MAX_POSTHUMOUS_BIRTH_YEARS:
            return SanityViolation(
                f"parent died {gap_years}y before child's birth (max plausible posthumous birth: "
                f"{MAX_POSTHUMOUS_BIRTH_YEARS}y)"
            )
    return None


def check_parent_child(parent: Person, child: Person) -> SanityViolation | None:
    return check_parent_child_birth_data(parent, child.birth_year)


def check_siblings(sibling_a: Person, sibling_b: Person) -> SanityViolation | None:
    date_a = parse_date(sibling_a.birth_year)
    date_b = parse_date(sibling_b.birth_year)
    if not date_a or not date_b:
        return None
    if date_a.month is None or date_a.day is None or date_b.month is None or date_b.day is None:
        return None  # only year known for one/both -- not enough precision to safely flag
    gap_days = abs(date_a.approx_day_number() - date_b.approx_day_number())
    if 0 < gap_days < MIN_SIBLING_GAP_DAYS:
        return SanityViolation(
            f"siblings' birth dates are only ~{gap_days} days apart -- implausible unless twins"
        )
    return None


def check_spouse_sex(spouse_a: Person, spouse_b: Person) -> SanityViolation | None:
    """A spouse edge between two people whose RECORDED sexes are equal.

    ``Person.sex`` is only ever set from an explicit structured label -- a
    ``husband:``/``wife:``/``father:``/``mother:`` row on a family sheet or
    a register's own Father/Mother column (D-14) -- never guessed from a
    name. So two endpoints both carrying a recorded sex, and the same one,
    is positive evidence that at least one of the two attachments is
    wrong: a prose pattern matched a columnar table row's remarks column
    (finding 21 Class 4), or two same-named people were blended into one
    identity (finding 21 Class 1c). The edge is withheld (INV-03: the
    check rejects the edge, never the person -- both nodes stay), and the
    caller logs the refusal at INFO: unlike a chronological mismatch this
    check cannot be confirmed from dates alone, so it is a soft guard,
    deliberately distinct from the engine's WARNING rejections (the
    finding's own wording).

    An unrecorded sex on either side stays the ordinary missing-data case,
    exactly like ``families()``' no-sex branch: absence means the source
    never stated it, which is no evidence of anything, so no guard, no
    note. The reason text deliberately shares no leading phrase with the
    same-sex two-parent note graph.families() emits ("Both recorded
    parents have the same recorded sex ...", the HUSB/WIFE slotting note)
    so a reviewer can tell the two conditions apart by note text alone."""
    if spouse_a.sex and spouse_b.sex and spouse_a.sex == spouse_b.sex:
        return SanityViolation(
            f"both spouses carry the same recorded sex ({spouse_a.sex})"
        )
    return None


def check_marriage_before_child_birth(
    parent: Person,
    child: Person,
    marriage_year: str | None,
    other_marriage_years: tuple[str | None, ...] = (),
) -> SanityViolation | None:
    """Chronological plausibility of a parent-child edge recorded from a
    family sheet, read against the parent's own recorded marriages
    (M042/S05, B1).

    ``marriage_year`` is the parent's recorded marriage to the child's OTHER
    recorded parent. When that marriage began more than
    ``MAX_MARRIAGE_AFTER_CHILD_BIRTH_YEARS`` after the child's birth AND the
    same parent has another recorded marriage that could account for the
    birth (its year is no later than the birth), the child belongs to that
    other union, not to this later-marriage identity. This is the
    reconstructed same-name-woman-across-two-marriages case: a child born
    years before the later marriage was attached to the later-marriage
    identity only because name-only matching fused the two women.

    Deliberately narrow (absence of evidence is not evidence of absence):
    both the marriage year and the child's birth year must be stated, and an
    earlier marriage of this same parent is required positive evidence. A
    child born before its parents' only recorded wedding is a real,
    everyday shape -- and the father in such a record is not a different
    person -- so without the earlier-union evidence this returns None and
    the edge keeps the ordinary path. A missing/unparseable year on either
    side never fires. Callers withhold the edge and keep both Person nodes
    (INV-03: a failed check rejects the edge, never the person)."""
    marriage = parse_date(marriage_year)
    birth = parse_date(child.birth_year)
    if marriage is None or birth is None:
        return None
    if marriage.year - birth.year <= MAX_MARRIAGE_AFTER_CHILD_BIRTH_YEARS:
        return None
    earlier_unions = [
        parsed for parsed in (parse_date(year) for year in other_marriage_years)
        if parsed is not None
        and parsed.year <= birth.year + MAX_MARRIAGE_AFTER_CHILD_BIRTH_YEARS
    ]
    if not earlier_unions:
        return None
    return SanityViolation(
        f"recorded marriage ({marriage.year}) to the child's other recorded parent is "
        f"{marriage.year - birth.year}y after {child.display_name()}'s birth ({birth.year}); "
        f"the child belongs to {parent.display_name()}'s earlier recorded marriage "
        f"({earlier_unions[0].year}) -- likely two same-named people fused across marriages"
    )


def check_marriage(spouse_a: Person, spouse_b: Person, marriage_year: str | None) -> SanityViolation | None:
    marriage = parse_date(marriage_year)
    if marriage is None:
        return None
    for spouse in (spouse_a, spouse_b):
        birth = parse_date(spouse.birth_year)
        if birth and marriage.year - birth.year < MIN_MARRIAGE_AGE_YEARS:
            return SanityViolation(
                f"{spouse.display_name()} would have been {marriage.year - birth.year} years old at "
                f"marriage (min plausible: {MIN_MARRIAGE_AGE_YEARS})",
                kind=MARRIAGE_TOO_YOUNG,
            )
        death = parse_date(spouse.death_year)
        if death and marriage.year > death.year:
            return SanityViolation(
                f"marriage year {marriage.year} is after {spouse.display_name()}'s death year {death.year}",
                kind=MARRIAGE_AFTER_DEATH,
            )
    return None
