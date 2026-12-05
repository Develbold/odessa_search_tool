"""Read-only plausibility check for a GEDCOM export (name-free by construction).

Measures the four acceptance targets of the export-plausibility work:

  1. same-sex marriages      -- a FAM whose HUSB and WIFE both carry a
     recorded SEX and the values are equal;
  2. accidental merges       -- death-before-birth on one INDI, a FAM whose
     parent and CHIL share one _STID (self-as-parent), a parent-child birth
     gap <= 0, and duplicate name+birth groups carrying no keep-distinct
     note;
  3. duplicated marriages    -- the same HUSB+WIFE pair in more than one
     FAM, or more than one MARR in one FAM;
  4. unproven facts          -- a BIRT/DEAT/MARR fact with no SOUR citation.

INV-05: prints counts and xrefs only; never a name, place or document text.
No writes, no network.
"""

from __future__ import annotations

import re
import sys
from collections import Counter, defaultdict

_RECORD_RE = re.compile(r"^0 (@[^@]+@) (\w+)")
_YEAR_RE = re.compile(r"(\d{3,4})")


def _year(text):
    match = _YEAR_RE.search(text) if text else None
    return int(match.group(1)) if match else None


class _Person:
    __slots__ = ("xref", "recorded_sex", "stid", "birth_yr", "death_yr", "notes")

    def __init__(self, xref):
        self.xref = xref
        self.recorded_sex = None
        self.stid = None
        self.birth_yr = None
        self.death_yr = None
        self.notes = []


class _Family:
    __slots__ = ("xref", "husb", "wife", "chil", "marr_count")

    def __init__(self, xref):
        self.xref = xref
        self.husb = None
        self.wife = None
        self.chil = []
        self.marr_count = 0


def _parse(path):
    persons = {}
    families = {}
    cur = None  # ('INDI', obj) | ('FAM', obj)
    block = None  # 'BIRT' | 'DEAT' inside an INDI
    with open(path, encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            line = raw.rstrip("\n")
            if line.startswith("0 "):
                match = _RECORD_RE.match(line)
                cur = None
                block = None
                if match and match.group(2) == "INDI":
                    person = _Person(match.group(1))
                    persons[person.xref] = person
                    cur = ("INDI", person)
                elif match and match.group(2) == "FAM":
                    family = _Family(match.group(1))
                    families[family.xref] = family
                    cur = ("FAM", family)
                continue
            if cur is None:
                continue
            kind, obj = cur
            if kind == "INDI":
                if line.startswith("1 SEX "):
                    obj.recorded_sex = line[6:].strip()
                elif line.startswith("1 _STID "):
                    obj.stid = line[8:].strip()
                elif line.startswith("1 BIRT"):
                    block = "BIRT"
                elif line.startswith("1 DEAT"):
                    block = "DEAT"
                elif line.startswith("1 ") and not line.startswith("2 "):
                    block = None
                elif block == "BIRT" and line.startswith("2 DATE "):
                    obj.birth_yr = _year(line[7:])
                elif block == "DEAT" and line.startswith("2 DATE "):
                    obj.death_yr = _year(line[7:])
                elif line.startswith("1 NOTE ") or line.startswith("2 CONT "):
                    obj.notes.append(line[7:] if line.startswith("1 NOTE") else line[7:])
            else:
                if line.startswith("1 HUSB "):
                    obj.husb = line[7:].strip()
                elif line.startswith("1 WIFE "):
                    obj.wife = line[7:].strip()
                elif line.startswith("1 CHIL "):
                    obj.chil.append(line[7:].strip())
                elif line.startswith("1 MARR"):
                    obj.marr_count += 1
    return persons, families


def _fact_citation_sets(path):
    """Per record: {tag: count of 2 SOUR lines directly under that fact}."""
    cited = defaultdict(int)
    total = Counter()
    cur_xref = None
    block = None
    with open(path, encoding="utf-8", errors="replace") as handle:
        for raw in handle:
            line = raw.rstrip("\n")
            if line.startswith("0 "):
                match = _RECORD_RE.match(line)
                cur_xref = match.group(1) if match else None
                block = None
                continue
            if cur_xref is None:
                continue
            if line.startswith("1 BIRT"):
                block = "BIRT"
                total[("BIRT", cur_xref)] += 1
                continue
            if line.startswith("1 DEAT"):
                block = "DEAT"
                total[("DEAT", cur_xref)] += 1
                continue
            if line.startswith("1 MARR"):
                block = "MARR"
                total[("MARR", cur_xref)] += 1
                continue
            if line.startswith("1 ") and not line.startswith("2 "):
                block = None
                continue
            if block and line.startswith("2 SOUR "):
                cited[(block, cur_xref)] += 1
    return total, cited


def analyze(path):
    persons, families = _parse(path)
    total, cited = _fact_citation_sets(path)

    same_sex = []
    for family in families.values():
        husb = persons.get(family.husb)
        wife = persons.get(family.wife)
        if (
            husb and wife
            and husb.recorded_sex in ("M", "F") and wife.recorded_sex == husb.recorded_sex
        ):
            same_sex.append(family.xref)

    death_before_birth = []
    for person in persons.values():
        if (
            person.birth_yr is not None
            and person.death_yr is not None
            and person.death_yr < person.birth_yr
        ):
            death_before_birth.append((person.xref, person.birth_yr, person.death_yr))

    self_as_parent = []
    for family in families.values():
        for child_ref in family.chil:
            child = persons.get(child_ref)
            if child is None or not child.stid:
                continue
            for parent_ref in (family.husb, family.wife):
                parent = persons.get(parent_ref)
                if parent is not None and parent.stid == child.stid:
                    self_as_parent.append((family.xref, parent_ref, child_ref))

    gap_non_positive = []
    for family in families.values():
        for child_ref in family.chil:
            child = persons.get(child_ref)
            if child is None or child.birth_yr is None:
                continue
            for parent_ref in (family.husb, family.wife):
                parent = persons.get(parent_ref)
                if parent is None or parent.birth_yr is None:
                    continue
                gap = child.birth_yr - parent.birth_yr
                if gap <= 0:
                    gap_non_positive.append((family.xref, parent_ref, child_ref, gap))

    duplicate_pairs = Counter()
    multi_marr_fams = []
    for family in families.values():
        if family.marr_count > 1:
            multi_marr_fams.append(family.xref)
        if family.husb and family.wife:
            duplicate_pairs[(family.husb, family.wife)] += 1
    duplicate_pairs = {
        pair: count for pair, count in duplicate_pairs.items() if count > 1
    }

    unsourced = {
        key: count
        for key, count in total.items()
        if cited[key] == 0
    }

    dup_name_birth_without_note = []
    groups = defaultdict(list)
    for person in persons.values():
        if person.birth_yr is not None:
            groups[person.birth_yr].append(person)
    for year, group in groups.items():
        if len(group) > 1:
            for person in group:
                if not any(
                    "Identity kept distinct" in note
                    or "verify this split is correct" in note
                    for note in person.notes
                ):
                    dup_name_birth_without_note.append(person.xref)

    return {
        "individuals": len(persons),
        "families": len(families),
        "same_sex_families": same_sex,
        "death_before_birth": death_before_birth,
        "self_as_parent": self_as_parent,
        "gap_non_positive": gap_non_positive,
        "duplicate_marriage_pairs": duplicate_pairs,
        "multi_marr_families": multi_marr_fams,
        "unsourced_facts": unsourced,
        "duplicate_name_birth_without_note": dup_name_birth_without_note,
    }


def report(path):
    result = analyze(path)
    print("=" * 70)
    print(path)
    print("=" * 70)
    print(f"individuals: {result['individuals']}  families: {result['families']}")
    print(f"same-sex families:                {len(result['same_sex_families'])}")
    print(f"death-before-birth:               {len(result['death_before_birth'])}")
    print(f"self-as-parent FAMs:              {len(result['self_as_parent'])}")
    print(f"parent-child gap<=0 pairs:        {len(result['gap_non_positive'])}")
    print(f"duplicate HUSB+WIFE pairs:        {len(result['duplicate_marriage_pairs'])}")
    print(f"FAMs with >1 MARR:                {len(result['multi_marr_families'])}")
    print(f"unsourced BIRT/DEAT/MARR facts:   {len(result['unsourced_facts'])}")
    print(
        "duplicate name+birth w/o note:   "
        f"{len(result['duplicate_name_birth_without_note'])}"
    )
    if result["same_sex_families"]:
        print(f"  same-sex: {result['same_sex_families'][:10]}")
    if result["death_before_birth"]:
        print(f"  d<birth: {result['death_before_birth'][:10]}")
    if result["self_as_parent"]:
        print(f"  self-parent: {result['self_as_parent'][:10]}")
    if result["gap_non_positive"]:
        print(f"  gap<=0: {result['gap_non_positive'][:10]}")
    if result["duplicate_marriage_pairs"]:
        print(f"  dup pairs: {list(result['duplicate_marriage_pairs'])[:10]}")
    if result["unsourced_facts"]:
        print(f"  unsourced: {list(result['unsourced_facts'])[:10]}")
    print()


if __name__ == "__main__":
    for path in sys.argv[1:]:
        report(path)
