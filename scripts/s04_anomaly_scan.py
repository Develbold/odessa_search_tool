"""Name-free anomaly scan for a blood-relatives GEDCOM export (M094/S04).

The pre-milestone anomaly review of the ``blood_relatives`` export was
produced by a one-off generator that lived in a deleted worktree, so the
class it measured (sections A..G of
``odessa_results/blood_relatives_anomaly_report.txt``) had no tracked
implementation to re-run. This module reconstructs that classification from
a GEDCOM alone, calibrated against the operator report: scanning the
pre-milestone export reproduces the report's per-section counts exactly
(``A=25 B=5 C=10 D=2 D2=2 E=3 F=5 G=19`` over ``INDI=123 FAM=25``).

The reconstruction is a *diff instrument*, not a copy of the one-off:

* sections A, C and E carry the intended M094 deltas (the identity born
  15 May 1844 loses its two withheld death rows, the identity born 1809
  gains the 28 Dec 1864 death, the ten children-born-after-parent's-death
  rows disappear, the phantom father-only family dissolves, the four folded
  infants gain their deaths);
* sections B, D, D2, F and G are the classes the milestone must NOT add to;
* every member is diffed by *identity anchor* (name + full birth date, with
  the death dates as the anchor for a b-less identity) rather than by GEDCOM
  xref ordinal, because xrefs are assigned by position inside the filtered
  subset and therefore renumber between exports.

Section rules (calibrated -- see ``tests/test_s04_anomaly_scan.py``):

* ``A``  -- an ``INDI`` carrying a ``DEAT`` event; ``rows`` counts the
  death-event ``3 PAGE`` sources (the per-person source-row count the
  operator report printed).
* ``B``  -- a ``CHIL`` whose birth *year* precedes the family's ``MARR``
  *year*. Year granularity is deliberate: the operator report excludes a
  child born earlier in the same calendar year as the marriage (a family
  with a 16 Mar child and a 29 May marriage is not listed), and including
  it would break calibration.
* ``C``  -- a ``CHIL`` whose birth *year* follows a parent's death *year*
  (the report's "per death-record year" reading).
* ``D``  -- one ``_STID`` held by more than one ``INDI`` record.
* ``D2`` -- one (name, full birth date, birth place) held by more than one
  distinct identity.
* ``E``  -- a ``FAM`` with a ``HUSB``, children and no ``WIFE`` node (the
  "mother edges exist only in prose" class). The operator report printed an
  empty ``mother-cells`` mapping for every such family, so the node shape
  is the classifier.
* ``F``  -- the family view of ``B``: one member per (family, pre-marital
  child) pair, reported with its family count.
* ``G``  -- an ``INDI`` with neither ``FAMC`` nor ``FAMS``.

INV-05: the rendering path prints xrefs, dates, counts, section letters and
``_STID`` prefixes -- never a name, place or register row. Names and places
are used only as in-memory identity keys and are hashed before they reach a
member key. ``render_report`` is asserted name-free by the tests.

Usage:
  python scripts/s04_anomaly_scan.py EXPORT.ged
  python scripts/s04_anomaly_scan.py EXPORT.ged --json
  python scripts/s04_anomaly_scan.py EXPORT.ged --expect A=25,B=5,C=10
  python scripts/s04_anomaly_scan.py --diff BEFORE.ged AFTER.ged --assert-intended
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

# Shared GEDCOM plumbing, so this scan and the S01/S04 replay verifier can
# never disagree about what a record or an event block is.
from scripts.s01_death_row_replay_verify import (  # noqa: E402
    _event_block,
    _fam_blocks,
    _indi_blocks,
    _notes_text,
    _sub_tag_values,
    _tag_values,
)

# Data anchors (birth/death dates only -- no name, no place). The same
# name-free anchors the S01 replay verifier uses for SC1/SC2.
_YOUNGER_BIRTH_DATE = "15 MAY 1844"
_ELDER_BIRTH_YEAR = "1809"
_ELDER_DEATH_DATE = "28 DEC 1864"
_INFANT_BIRTH_DATES = ("31 AUG 1866", "23 JAN 1870", "25 FEB 1871", "22 JAN 1874")
_INFANT_DEATH_DATES = ("20 OCT 1867", "28 JAN 1870", "27 FEB 1871", "23 JAN 1874")

SECTION_ORDER = ("A", "B", "C", "D", "D2", "E", "F", "G")

_XREF_NUMBER = re.compile(r"(\d+)")


def _normalized(value: str) -> str:
    return " ".join(value.split()).upper()


def _year_of(value: str) -> int | None:
    """The year a GEDCOM date states, or None.

    GEDCOM dates in these exports are ``D MON YYYY``, ``MON YYYY`` or
    ``YYYY``; the last 3-4 digit run is the year in all three.
    """
    years = re.findall(r"\b(\d{3,4})\b", value or "")
    return int(years[-1]) if years else None


def _digest(*parts: str) -> str:
    joined = "\x1f".join(parts)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _xref_sort_key(xref: str) -> int:
    match = _XREF_NUMBER.search(xref)
    return int(match.group(1)) if match else 0


@dataclass(frozen=True)
class Person:
    """One INDI record, reduced to the fields the classifier needs."""

    xref: str
    name: str
    birth_date: str
    birth_place: str
    death_dates: tuple[str, ...]
    death_sources: int
    note_lines: int
    stid: str | None
    famc: tuple[str, ...]
    fams: tuple[str, ...]

    @property
    def anchor(self) -> str:
        """The name-free identity anchor: the full birth date, or ''."""
        return self.birth_date

    @property
    def key(self) -> str:
        """A stable identity key, independent of the GEDCOM xref.

        Name + full birth date is the engine's own identity split key; a
        b-less identity falls back to name + its recorded death dates so
        two b-less same-named people stay distinct.
        """
        if self.birth_date:
            return _digest("person", self.name, self.birth_date)
        return _digest("person", self.name, "", *self.death_dates)


@dataclass(frozen=True)
class Family:
    """One FAM record."""

    xref: str
    husbands: tuple[str, ...]
    wives: tuple[str, ...]
    children: tuple[str, ...]
    marriage_date: str


@dataclass(frozen=True)
class Member:
    """One classified anomaly, diffable across two exports.

    ``key`` is content-derived (participants plus the section's scalar, e.g.
    a marriage year) so the same anomaly in two exports compares equal even
    though the xrefs renumbered. ``anchors`` keeps the name-free birth dates
    of the participants, in the section's documented order, so a check can
    anchor on data instead of an ordinal.
    """

    key: str
    participants: tuple[str, ...]
    anchors: tuple[str, ...]
    line: str


@dataclass
class Scan:
    source_sha256: str
    individuals: int
    families: int
    universe: frozenset[str]
    sections: dict[str, tuple[Member, ...]] = field(default_factory=dict)

    def count(self, letter: str) -> int:
        return len(self.sections.get(letter, ()))

    def counts(self) -> dict[str, int]:
        return {letter: self.count(letter) for letter in SECTION_ORDER}

    def members(self, letter: str) -> tuple[Member, ...]:
        return self.sections.get(letter, ())


def _person(xref: str, lines: list[str]) -> Person:
    names = _tag_values(lines, "NAME")
    birth_dates = _sub_tag_values(lines, "BIRT", "DATE")
    birth_places = _sub_tag_values(lines, "BIRT", "PLAC")
    death_dates = _sub_tag_values(lines, "DEAT", "DATE")
    death_event = _event_block(lines, "DEAT")
    stids = _tag_values(lines, "_STID")
    return Person(
        xref=xref,
        name=names[0] if names else "",
        birth_date=_normalized(birth_dates[0]) if birth_dates else "",
        birth_place=_normalized(birth_places[0]) if birth_places else "",
        death_dates=tuple(_normalized(value) for value in death_dates),
        death_sources=sum(1 for line in death_event if line.startswith("3 PAGE")),
        note_lines=len(_notes_text(lines).splitlines()),
        stid=stids[0] if stids else None,
        famc=tuple(_tag_values(lines, "FAMC")),
        fams=tuple(_tag_values(lines, "FAMS")),
    )


def _family(xref: str, lines: list[str]) -> Family:
    marriage_dates = _sub_tag_values(lines, "MARR", "DATE")
    return Family(
        xref=xref,
        husbands=tuple(_tag_values(lines, "HUSB")),
        wives=tuple(_tag_values(lines, "WIFE")),
        children=tuple(_tag_values(lines, "CHIL")),
        marriage_date=_normalized(marriage_dates[0]) if marriage_dates else "",
    )


def _index(text: str) -> tuple[dict[str, Person], dict[str, Family]]:
    persons = {
        xref: _person(xref, lines) for xref, lines in _indi_blocks(text).items()
    }
    families = {
        xref: _family(xref, lines) for xref, lines in _fam_blocks(text).items()
    }
    return persons, families


def _person_list(people: tuple[Person, ...]) -> str:
    return ",".join(person.xref for person in people)


def _section_a(persons: dict[str, Person]) -> list[Member]:
    members: list[Member] = []
    for person in persons.values():
        if not person.death_dates:
            continue
        members.append(
            Member(
                key=_digest("A", person.key, *person.death_dates),
                participants=(person.key,),
                anchors=(person.anchor,),
                line=(
                    f"- {person.xref} b.['{person.birth_date}'] "
                    f"DEAT={list(person.death_dates)} rows={person.death_sources}"
                ),
            )
        )
    return sorted(members, key=lambda m: _xref_sort_key(m.line.split()[1]))


def _premarital_pairs(
    persons: dict[str, Person], families: dict[str, Family],
) -> list[tuple[Family, int, Person, int]]:
    """(family, marriage year, child, birth year) for birth year < marriage year."""
    pairs: list[tuple[Family, int, Person, int]] = []
    for family in families.values():
        marriage_year = _year_of(family.marriage_date)
        if marriage_year is None:
            continue
        for child_xref in family.children:
            child = persons.get(child_xref)
            if child is None:
                continue
            birth_year = _year_of(child.birth_date)
            if birth_year is not None and birth_year < marriage_year:
                pairs.append((family, marriage_year, child, birth_year))
    return pairs


def _parent_pairs(
    family: Family, persons: dict[str, Person],
) -> list[tuple[str, Person]]:
    pairs: list[tuple[str, Person]] = []
    for role, xrefs in (("HUSB", family.husbands), ("WIFE", family.wives)):
        for xref in xrefs:
            parent = persons.get(xref)
            if parent is not None:
                pairs.append((role, parent))
    return pairs


def _section_b(
    persons: dict[str, Person], families: dict[str, Family],
) -> list[Member]:
    members: list[Member] = []
    for family, marriage_year, child, birth_year in _premarital_pairs(persons, families):
        parents = _parent_pairs(family, persons)
        members.append(
            Member(
                key=_digest(
                    "B", child.key, str(marriage_year),
                    *sorted(parent.key for _role, parent in parents),
                ),
                participants=(child.key, *(parent.key for _role, parent in parents)),
                anchors=(child.anchor, *(parent.anchor for _role, parent in parents)),
                line=(
                    f"- {family.xref} m.{marriage_year} <- "
                    f"{child.xref} b.{birth_year}"
                ),
            )
        )
    return sorted(
        members,
        key=lambda m: (_xref_sort_key(m.line.split()[1]), m.line),
    )


def _section_c(
    persons: dict[str, Person], families: dict[str, Family],
) -> list[Member]:
    members: list[Member] = []
    for family in families.values():
        parents = _parent_pairs(family, persons)
        if not parents:
            continue
        for child_xref in family.children:
            child = persons.get(child_xref)
            if child is None:
                continue
            birth_year = _year_of(child.birth_date)
            if birth_year is None:
                continue
            for role, parent in parents:
                death_year = _year_of(
                    parent.death_dates[0] if parent.death_dates else ""
                )
                if death_year is None or birth_year <= death_year:
                    continue
                members.append(
                    Member(
                        key=_digest("C", child.key, parent.key, str(death_year)),
                        participants=(child.key, parent.key),
                        anchors=(child.anchor, parent.anchor),
                        line=(
                            f"- {family.xref}: {child.xref} b.{birth_year} > "
                            f"{role} {parent.xref} d.{death_year}"
                        ),
                    )
                )
                break
    return sorted(
        members,
        key=lambda m: (_xref_sort_key(m.line.split()[1]), m.line),
    )


def _section_d(persons: dict[str, Person]) -> list[Member]:
    groups: dict[str, list[Person]] = {}
    for person in persons.values():
        if person.stid:
            groups.setdefault(person.stid, []).append(person)
    members: list[Member] = []
    for stid, group in groups.items():
        if len(group) < 2:
            continue
        ordered = tuple(sorted(group, key=lambda p: _xref_sort_key(p.xref)))
        participants = tuple(sorted({person.key for person in ordered}))
        members.append(
            Member(
                key=_digest("D", *participants),
                participants=participants,
                anchors=tuple(sorted(person.anchor for person in ordered)),
                line=f"- {_person_list(ordered)} STID={stid[:8]}",
            )
        )
    return sorted(members, key=lambda m: _xref_sort_key(m.line.split()[1]))


def _section_d2(persons: dict[str, Person]) -> list[Member]:
    groups: dict[tuple[str, str, str], list[Person]] = {}
    for person in persons.values():
        if not person.birth_date:
            continue
        groups.setdefault(
            (person.name, person.birth_date, person.birth_place), []
        ).append(person)
    members: list[Member] = []
    for (name, birth_date, birth_place), group in groups.items():
        if len(group) < 2:
            continue
        ordered = tuple(sorted(group, key=lambda p: _xref_sort_key(p.xref)))
        participants = tuple(sorted({person.key for person in ordered}))
        members.append(
            Member(
                key=_digest("D2", name, birth_date, birth_place),
                participants=participants,
                anchors=(birth_date,),
                line=f"- {_person_list(ordered)} b.{birth_date} n={len(ordered)}",
            )
        )
    return sorted(members, key=lambda m: _xref_sort_key(m.line.split()[1]))


def _section_e(
    persons: dict[str, Person], families: dict[str, Family],
) -> list[Member]:
    members: list[Member] = []
    for family in families.values():
        if not family.husbands or family.wives or not family.children:
            continue
        husband = persons.get(family.husbands[0])
        if husband is None:
            continue
        children = [
            persons[xref] for xref in family.children if xref in persons
        ]
        if not children:
            continue
        members.append(
            Member(
                key=_digest(
                    "E", husband.key, *sorted(child.key for child in children)
                ),
                participants=(husband.key, *(child.key for child in children)),
                anchors=(husband.anchor, *(child.anchor for child in children)),
                line=(
                    f"- {family.xref} HUSB={husband.xref} "
                    f"nchil={len(family.children)}"
                ),
            )
        )
    return sorted(members, key=lambda m: _xref_sort_key(m.line.split()[1]))


def _section_f(
    persons: dict[str, Person], families: dict[str, Family],
) -> list[Member]:
    members: list[Member] = []
    for family, marriage_year, child, birth_year in _premarital_pairs(persons, families):
        parents = _parent_pairs(family, persons)
        members.append(
            Member(
                # Same key material as section B: a family's xref renumbers
                # between exports, so it can never be a diff key.
                key=_digest(
                    "F", child.key, str(marriage_year),
                    *sorted(parent.key for _role, parent in parents),
                ),
                participants=(child.key, *(parent.key for _role, parent in parents)),
                anchors=(child.anchor, *(parent.anchor for _role, parent in parents)),
                line=(
                    f"- {family.xref} m.{marriage_year}: "
                    f"{child.xref} b.{birth_year}"
                ),
            )
        )
    return sorted(
        members,
        key=lambda m: (_xref_sort_key(m.line.split()[1]), m.line),
    )


def _section_g(persons: dict[str, Person]) -> list[Member]:
    members: list[Member] = []
    for person in persons.values():
        if person.famc or person.fams:
            continue
        members.append(
            Member(
                key=_digest("G", person.key),
                participants=(person.key,),
                anchors=(person.anchor,),
                line=(
                    f"- {person.xref} b.{person.birth_date or '?'} "
                    f"[{person.note_lines} note/continuation lines]"
                ),
            )
        )
    return sorted(members, key=lambda m: _xref_sort_key(m.line.split()[1]))


def scan_text(text: str, *, source_sha256: str = "") -> Scan:
    persons, families = _index(text)
    return Scan(
        source_sha256=source_sha256,
        individuals=len(persons),
        families=len(families),
        universe=frozenset(person.key for person in persons.values()),
        sections={
            "A": tuple(_section_a(persons)),
            "B": tuple(_section_b(persons, families)),
            "C": tuple(_section_c(persons, families)),
            "D": tuple(_section_d(persons)),
            "D2": tuple(_section_d2(persons)),
            "E": tuple(_section_e(persons, families)),
            "F": tuple(_section_f(persons, families)),
            "G": tuple(_section_g(persons)),
        },
    )


def scan_gedcom(path: Path) -> Scan:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise SystemExit(f"s04_anomaly_scan: cannot read {path.name}: {exc}")
    text = data.decode("utf-8", errors="replace")
    if "0 " not in text[:200] and "INDI" not in text:
        raise SystemExit(
            f"s04_anomaly_scan: {path.name} is not a GEDCOM export "
            "(no record header found)"
        )
    scan = scan_text(
        text, source_sha256=hashlib.sha256(data).hexdigest()[:12]
    )
    if not scan.individuals:
        raise SystemExit(
            f"s04_anomaly_scan: {path.name} contains no INDI records; a scan "
            "over an empty export is not evidence"
        )
    return scan


_SECTION_TITLES = {
    "A": "Persons carrying a DEAT event (source-row count per person)",
    "B": "Children born before their parents' marriage (birth year < marriage year)",
    "C": "Children born after their parent's death (birth year > death year)",
    "D": "Same _STID exported twice",
    "D2": "Same name + full birth date + place on distinct identities (redacted)",
    "E": "Families with no WIFE node holding children",
    "F": "Children of spouse-prior-marriage households (family view of B)",
    "G": "Individuals with no FAMC/FAMS",
}


def render_report(scan: Scan) -> str:
    """Render the scan name-free: xrefs, dates, counts, section letters."""
    lines = [
        f"# Anomaly scan (name-free): source_sha256={scan.source_sha256}",
        f"INDI={scan.individuals} FAM={scan.families}",
        "",
    ]
    for letter in SECTION_ORDER:
        members = scan.members(letter)
        lines.append(f"## {letter}. {_SECTION_TITLES[letter]}")
        lines.extend(member.line for member in members)
        if letter == "F":
            families = {member.line.split()[1] for member in members}
            noun = "family" if len(families) == 1 else "families"
            lines.append(
                f"(count: {len(members)} pairs in {len(families)} {noun})"
            )
        else:
            lines.append(f"(count: {len(members)})")
        lines.append("")
    return "\n".join(lines)


def _scan_to_dict(scan: Scan) -> dict[str, object]:
    return {
        "source_sha256": scan.source_sha256,
        "individuals": scan.individuals,
        "families": scan.families,
        "counts": scan.counts(),
        "sections": {
            letter: [
                {
                    "key": member.key,
                    "participants": list(member.participants),
                    "anchors": list(member.anchors),
                    "line": member.line,
                }
                for member in scan.members(letter)
            ]
            for letter in SECTION_ORDER
        },
    }


@dataclass(frozen=True)
class SectionDiff:
    letter: str
    base: int
    after: int
    shared: int
    dropped: int
    gone: int
    new_instance: int
    new: int


def _classify(
    before: tuple[Member, ...], after: tuple[Member, ...],
    base_universe: frozenset[str], after_universe: frozenset[str],
) -> tuple[int, int, int, int, int]:
    before_keys = {member.key: member for member in before}
    after_keys = {member.key: member for member in after}
    shared = len(before_keys.keys() & after_keys.keys())
    dropped = 0
    gone = 0
    for key, member in before_keys.items():
        if key in after_keys:
            continue
        if all(participant in after_universe for participant in member.participants):
            dropped += 1
        else:
            gone += 1
    new_instance = 0
    new = 0
    for key, member in after_keys.items():
        if key in before_keys:
            continue
        if all(participant in base_universe for participant in member.participants):
            new_instance += 1
        else:
            new += 1
    return shared, dropped, gone, new_instance, new


def diff_scans(before: Scan, after: Scan) -> list[SectionDiff]:
    """Attribute every section's delta to the shared identity population.

    ``dropped``/``gone`` partition the members only ``before`` has (dropped:
    every participant still exists in ``after``; gone: a participant no
    longer does). ``new_instance``/``new`` partition the members only
    ``after`` has (new_instance: every participant already existed before --
    the only bucket a "must stay unchanged" class may not grow; new: at
    least one participant is newly reached).
    """
    diffs: list[SectionDiff] = []
    for letter in SECTION_ORDER:
        before_members = before.members(letter)
        after_members = after.members(letter)
        shared, dropped, gone, new_instance, new = _classify(
            before_members, after_members, before.universe, after.universe,
        )
        diffs.append(
            SectionDiff(
                letter=letter,
                base=len(before_members),
                after=len(after_members),
                shared=shared,
                dropped=dropped,
                gone=gone,
                new_instance=new_instance,
                new=new,
            )
        )
    return diffs


@dataclass(frozen=True)
class IntendedCheck:
    check_id: str
    ok: bool
    detail: str


def _members_with_anchor(
    members: tuple[Member, ...], anchor: str, *, position: int = 0,
) -> list[Member]:
    return [
        member for member in members
        if len(member.anchors) > position and member.anchors[position] == anchor
    ]


def _has_death_marker(member: Member, date: str) -> bool:
    """Is ``date`` one of the member's rendered DEAT values?"""
    if "DEAT=" not in member.line:
        return False
    deaths = member.line.split("DEAT=", 1)[1].split(" rows=", 1)[0]
    return date in deaths


def intended_checks(before: Scan, after: Scan) -> list[IntendedCheck]:
    """The SC5 intended deltas, anchored on dates (never on an xref)."""
    checks: list[IntendedCheck] = []

    base_younger = _members_with_anchor(before.members("A"), _YOUNGER_BIRTH_DATE)
    after_younger = _members_with_anchor(after.members("A"), _YOUNGER_BIRTH_DATE)
    checks.append(
        IntendedCheck(
            check_id="A-younger-death-removed",
            ok=bool(base_younger) and not after_younger,
            detail=(
                f"identity born {_YOUNGER_BIRTH_DATE}: base_deat_members="
                f"{len(base_younger)} after_deat_members={len(after_younger)}"
            ),
        )
    )

    after_elder = _members_with_anchor(after.members("A"), _ELDER_BIRTH_YEAR)
    elder_with_death = [
        member for member in after_elder
        if _has_death_marker(member, _ELDER_DEATH_DATE)
    ]
    checks.append(
        IntendedCheck(
            check_id="A-elder-death-added",
            ok=bool(elder_with_death),
            detail=(
                f"identity born {_ELDER_BIRTH_YEAR}: after members="
                f"{len(after_elder)} carrying {_ELDER_DEATH_DATE}="
                f"{len(elder_with_death)}"
            ),
        )
    )

    base_c = _members_with_anchor(before.members("C"), _YOUNGER_BIRTH_DATE, position=1)
    after_c = _members_with_anchor(after.members("C"), _YOUNGER_BIRTH_DATE, position=1)
    checks.append(
        IntendedCheck(
            check_id="C-impossible-children-cleared",
            ok=bool(base_c) and not after_c,
            detail=(
                f"children of the {_YOUNGER_BIRTH_DATE} parent born after its "
                f"death: base={len(base_c)} after={len(after_c)}"
            ),
        )
    )

    def phantom_families(scan: Scan) -> list[Member]:
        # The fixed shape is the father-only family holding the TWO b-less
        # phantom children. A single-child father-only family for a real,
        # newly reached son is the pre-existing E class (the mother edge
        # exists only in the register row), not the phantom this milestone
        # dissolved: it is reported, not asserted away.
        return [
            member for member in _members_with_anchor(
                scan.members("E"), _YOUNGER_BIRTH_DATE, position=0,
            )
            if "nchil=2" in member.line
        ]

    base_phantom = phantom_families(before)
    after_phantom = phantom_families(after)
    after_single = [
        member for member in _members_with_anchor(
            after.members("E"), _YOUNGER_BIRTH_DATE, position=0,
        )
        if "nchil=1" in member.line
    ]
    checks.append(
        IntendedCheck(
            check_id="E-phantom-father-only-family-gone",
            ok=len(base_phantom) == 1 and not after_phantom,
            detail=(
                "2-child father-only families under the "
                f"{_YOUNGER_BIRTH_DATE} identity: base={len(base_phantom)} "
                f"after={len(after_phantom)} (single-child families: "
                f"after={len(after_single)})"
            ),
        )
    )

    after_a = after.members("A")
    infants_with_death = sum(
        1 for birth, death in zip(_INFANT_BIRTH_DATES, _INFANT_DEATH_DATES)
        if any(
            _has_death_marker(member, death)
            for member in _members_with_anchor(after_a, birth)
        )
    )
    base_a = before.members("A")
    infants_in_base = sum(
        1 for birth in _INFANT_BIRTH_DATES
        if _members_with_anchor(base_a, birth)
    )
    checks.append(
        IntendedCheck(
            check_id="A-infant-deaths-attached",
            ok=infants_with_death == len(_INFANT_BIRTH_DATES) and infants_in_base == 0,
            detail=(
                f"infant birth identities carrying their pinned death: "
                f"after={infants_with_death}/{len(_INFANT_BIRTH_DATES)} "
                f"base_members={infants_in_base}"
            ),
        )
    )
    return checks


def _diff_to_dict(
    before: Scan, after: Scan, diffs: list[SectionDiff],
    checks: list[IntendedCheck] | None,
) -> dict[str, object]:
    return {
        "before": {
            "source_sha256": before.source_sha256,
            "individuals": before.individuals,
            "families": before.families,
        },
        "after": {
            "source_sha256": after.source_sha256,
            "individuals": after.individuals,
            "families": after.families,
        },
        "sections": [
            {
                "letter": diff.letter,
                "base": diff.base,
                "after": diff.after,
                "shared": diff.shared,
                "dropped": diff.dropped,
                "gone": diff.gone,
                "new_instance": diff.new_instance,
                "new": diff.new,
            }
            for diff in diffs
        ],
        "intended_checks": (
            None if checks is None
            else [
                {"check_id": check.check_id, "ok": check.ok, "detail": check.detail}
                for check in checks
            ]
        ),
    }


def render_diff(
    before: Scan, after: Scan, diffs: list[SectionDiff],
    checks: list[IntendedCheck] | None = None,
    require_unchanged: tuple[str, ...] = (),
) -> str:
    lines = [
        "# Section diff (name-free)",
        f"before source_sha256={before.source_sha256} "
        f"INDI={before.individuals} FAM={before.families}",
        f"after  source_sha256={after.source_sha256} "
        f"INDI={after.individuals} FAM={after.families}",
        "",
        "section  base  after  shared  dropped  gone  new_instance  new",
    ]
    for diff in diffs:
        lines.append(
            f"{diff.letter:<7} {diff.base:>5} {diff.after:>6} "
            f"{diff.shared:>7} {diff.dropped:>8} {diff.gone:>5} "
            f"{diff.new_instance:>13} {diff.new:>4}"
        )
    if checks:
        lines.extend(["", "# Intended-delta checks"])
        for check in checks:
            lines.append(
                f"[{'PASS' if check.ok else 'FAIL'}] {check.check_id}: {check.detail}"
            )
    if require_unchanged:
        lines.extend(["", "# Unchanged-class measurement (new instances only)"])
        by_letter = {diff.letter: diff for diff in diffs}
        for letter in require_unchanged:
            diff = by_letter[letter]
            status = "PASS" if diff.new_instance == 0 else "FLAG"
            lines.append(
                f"[{status}] {letter}: new_instance={diff.new_instance} "
                f"(base={diff.base} after={diff.after} shared={diff.shared} "
                f"dropped={diff.dropped} gone={diff.gone} new={diff.new})"
            )
    verdict = "pass"
    if checks and not all(check.ok for check in checks):
        verdict = "fail"
    if require_unchanged:
        by_letter = {diff.letter: diff for diff in diffs}
        if any(by_letter[letter].new_instance for letter in require_unchanged):
            verdict = "fail"
    lines.extend(["", f"verdict={verdict}"])
    return "\n".join(lines)


def _parse_expectation(spec: str) -> dict[str, int]:
    expected: dict[str, int] = {}
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise SystemExit(
                f"s04_anomaly_scan: --expect entry {part!r} is not LETTER=COUNT"
            )
        letter, _, value = part.partition("=")
        letter = letter.strip().upper()
        if letter not in SECTION_ORDER:
            raise SystemExit(
                f"s04_anomaly_scan: --expect letter {letter!r} is not one of "
                f"{','.join(SECTION_ORDER)}"
            )
        try:
            expected[letter] = int(value)
        except ValueError:
            raise SystemExit(
                f"s04_anomaly_scan: --expect count {value!r} is not an integer"
            )
    return expected


def _check_expectation(scan: Scan, expected: dict[str, int]) -> list[str]:
    counts = scan.counts()
    return [
        f"{letter}: expected {value} got {counts[letter]}"
        for letter, value in expected.items()
        if counts[letter] != value
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Name-free anomaly scan (sections A..G) of a blood-relatives "
            "GEDCOM export, with a diff mode for two exports."
        ),
    )
    parser.add_argument(
        "path", nargs="?", type=Path,
        help="a GEDCOM export to scan (omit with --diff)",
    )
    parser.add_argument(
        "--json", action="store_true", help="emit JSON instead of a report",
    )
    parser.add_argument(
        "--expect", default=None,
        help="comma-separated LETTER=COUNT calibration, e.g. A=25,B=5",
    )
    parser.add_argument(
        "--diff", nargs=2, metavar=("BEFORE", "AFTER"), type=Path, default=None,
        help="diff two exports section by section",
    )
    parser.add_argument(
        "--assert-intended", action="store_true",
        help="fail unless every SC5 intended delta is measured",
    )
    parser.add_argument(
        "--require-unchanged", default=None,
        help="comma-separated letters whose new_instance count must be 0",
    )
    args = parser.parse_args(argv)

    require_unchanged: tuple[str, ...] = ()
    if args.require_unchanged:
        require_unchanged = tuple(
            letter.strip().upper()
            for letter in args.require_unchanged.split(",")
            if letter.strip()
        )
        unknown = [letter for letter in require_unchanged if letter not in SECTION_ORDER]
        if unknown:
            raise SystemExit(
                "s04_anomaly_scan: --require-unchanged letters not in "
                f"{','.join(SECTION_ORDER)}: {','.join(unknown)}"
            )

    if args.diff is not None:
        before = scan_gedcom(args.diff[0])
        after = scan_gedcom(args.diff[1])
        diffs = diff_scans(before, after)
        checks = intended_checks(before, after) if args.assert_intended else None
        if args.json:
            print(json.dumps(_diff_to_dict(before, after, diffs, checks), indent=2))
        else:
            print(render_diff(before, after, diffs, checks, require_unchanged))
        failed = bool(checks) and not all(check.ok for check in checks)
        if require_unchanged:
            by_letter = {diff.letter: diff for diff in diffs}
            failed = failed or any(
                by_letter[letter].new_instance for letter in require_unchanged
            )
        return 1 if failed else 0

    if args.path is None:
        raise SystemExit("s04_anomaly_scan: pass an export to scan or --diff BEFORE AFTER")

    scan = scan_gedcom(args.path)
    failures: list[str] = []
    if args.expect:
        failures = _check_expectation(scan, _parse_expectation(args.expect))
    if args.json:
        print(json.dumps(_scan_to_dict(scan), indent=2))
    else:
        print(render_report(scan))
    for failure in failures:
        print(f"calibration mismatch: {failure}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
