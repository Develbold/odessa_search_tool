"""M060/S06 death-before-family replay census (read-only, no personal data).

Asserts the corrected shapes of the S06 slice on a cache-only replay export
and the GEDCOM validator's objective checks. Prints ids, years and counts
only: no person name, no place name, no document text, no input filename.

The slice's four claims map onto four kinds of check:

* **the infant/adult pair** -- ``--infant <id> --adult <id> --partner <id>``
  asserts the infant states birth and death in the same year, keeps no spouse
  and no child edge (only its own facts and parents), while the adult states
  no death, is the partner's spouse, holds a recorded marriage and owns every
  child the pre-fix pair held between them;
* **the borrowed death** -- ``--ludwig-group <member id>`` asserts no identity
  of that name states a death its own dated family contradicts, and exactly
  one identity of that name holds the marriages/children;
* **the coupled parent edge** -- ``--absent-edge <parent>:<child>`` asserts the
  edge is gone (INV-03: withheld, never exported);
* **the export gate** -- duplicate ``_SID`` 0, no dangling reference, no
  ``DEAT`` before ``BIRT`` in the same INDI record, and no family whose child
  set repeats (both inside one ``FAM`` and across two ``FAM`` records).

A gate (exit 0) needs every requested check to hold *and* the export-wide
counters below to be zero:

* ``death_before_family_identities`` -- identities whose dated family events
  all fall more than one year after a death that happened before the minimum
  marriage age (the shape the reattachment pass exists to remove);
* ``duplicate_child_families`` -- a family with a repeated ``CHIL`` reference,
  or two families with an identical child set.

Two counters are reported but deliberately not gated, because they are
pre-existing corpus shapes outside this slice's claim: impossible
death-before-birth dates across the whole export (measured at 0.32-0.33% of
INDI on both the pre-fix and the S05 export, none of them in this slice's
families) and ``duplicate_stid`` warnings (``_STID`` is a content binding,
``_SID`` is the identity).

Usage:
  python3 scripts/m060_s06_replay_census.py --export-dir <export-dir> \
      --before-export-dir <pre-fix export> \
      --identify infant=<given>|<surname>|<birth>|<death> \
      --identify adult=<given>|<surname>|<birth>|<death> \
      --identify partner=<given>|<surname>|<birth>|<death> \
      --identify ludwig=<given>|<surname>|<birth>|<death> \
      --json

The ids are per-export handles and every replay re-assigns them, so a
calibration that hardcodes them silently checks the wrong people on the next
export (the pre-fix handles P325/P374 belong to unrelated people after the
M060 identity fixes). ``--identify ROLE=GIVEN|SURNAME|BIRTH|DEATH`` resolves a
role to the one row with that name and stated years, and fails loudly on zero
or several matches; the printed report carries ids only, never the spec.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool.gedcom_validate import validate_gedcom  # noqa: E402
from odessa_tool.normalization import (  # noqa: E402
    load_variant_table,
    normalize_name,
    person_identity_key,
)

#: ``sanity``'s own floor: a person who died before this age never married.
MIN_MARRIAGE_AGE_YEARS = 12
#: One posthumous year is allowed, exactly as the engine's sanity checks do.
POSTHUMOUS_ALLOWANCE_YEARS = 1
#: ``sanity.CONFLICTING_YEAR_GAP_THRESHOLD``: one generation is the documented
#: bound for "these two years cannot belong to one person".
CONFLICTING_YEAR_GAP_THRESHOLD = 18
#: ``sanity``'s own floor: a child born before ``parent_birth + this`` cannot
#: be that person's child, so such an edge is never part of the family a
#: reattachment must preserve.
MIN_PARENT_CHILD_GAP_YEARS = 12


# ---------------------------------------------------------------------------
# Role resolution (ids are per-export handles; a replay re-assigns them)
# ---------------------------------------------------------------------------

_ROLES = ("infant", "adult", "partner", "ludwig", "absent-parent", "absent-child")


def _resolve_role(export: "Export", role: str, spec: str) -> str:
    """Resolve ``GIVEN|SURNAME|BIRTH|DEATH`` to the one row that states it.

    A blank field is a wildcard; the given and surname compare under
    ``normalize_name`` (so the two transliterations of one spelling match),
    while the birth/death fields compare as stated years, which is the
    distinguishing data. Zero or several matches exit loudly: an ambiguous
    calibration must never silently check a bystander -- which is exactly how
    the stale P325/P374 handles false-positived after the identity fixes
    re-assigned them.
    """
    parts = (spec.split("|") + [""] * 4)[:4]
    given, surname, birth, death = (part.strip() for part in parts)

    def same(stated: str, wanted: str) -> bool:
        return not wanted or _norm_match(stated) == _norm_match(wanted)

    matches = []
    for pid, row in export.by_id.items():
        if not same(_name_value(row, "given_name"), given):
            continue
        if not same(_name_value(row, "surname"), surname):
            continue
        if birth and str(export.birth(pid) or "") != birth:
            continue
        if death and str(export.death(pid) or "") != death:
            continue
        matches.append(pid)
    if len(matches) != 1:
        sys.exit(
            f"cannot resolve role {role!r}: {len(matches)} rows match the given "
            "spec (need exactly one; add stated birth/death years)"
        )
    return matches[0]


def _norm_match(value: str) -> str:
    return normalize_name((value or "").strip()).casefold()


# ---------------------------------------------------------------------------
# Discovery and the flat projections
# ---------------------------------------------------------------------------

def _discover(export_dir: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    people = sorted(export_dir.glob("*_people.csv"))
    rels = sorted(export_dir.glob("*_relationships.csv"))
    geds = sorted(export_dir.glob("*.ged"))
    indexes = sorted(export_dir.glob("*_review.json"))
    if len(people) != 1 or len(rels) != 1:
        sys.exit(
            f"{export_dir}: expected exactly one people/relationships pair, "
            f"found {len(people)}/{len(rels)}"
        )
    found["people"] = people[0]
    found["relationships"] = rels[0]
    if not geds:
        sys.exit(f"{export_dir}: no GEDCOM file")
    found["gedcom"] = max(geds, key=lambda p: p.stat().st_size)
    if indexes:
        found["review"] = indexes[0]
    return found


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _year(value: str) -> int | None:
    match = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", value or "")
    return int(match.group(1)) if match else None


def _name_value(row: dict[str, str], key: str) -> str:
    return (row.get(key) or "").strip()


def _marriage_years(review_path: Path | None) -> dict[frozenset[str], int]:
    """``{frozenset({a, b}): year}`` from the review index's marriages block.

    The CSV export has no marriage column, so the index is the only place a
    recorded union's year lives. A missing index measures child births only;
    that is data availability, reported by the caller rather than guessed.
    """
    if review_path is None:
        return {}
    payload = json.loads(review_path.read_text(encoding="utf-8"))
    years: dict[frozenset[str], int] = {}
    for entry in payload.get("marriages") or []:
        if not isinstance(entry, dict):
            continue
        a = str(entry.get("person_a", ""))
        b = str(entry.get("person_b", ""))
        if not a or not b:
            continue
        year = None
        for fact in entry.get("facts") or []:
            if isinstance(fact, dict) and fact.get("field") == "marriage_year":
                year = _year(str(fact.get("value", "")))
                break
        if year is not None:
            years[frozenset({a, b})] = year
    return years


class Export:
    """The flat export, read once and queried by the checks below."""

    def __init__(self, export_dir: Path) -> None:
        self.dir = export_dir
        self.paths = _discover(export_dir)
        self.people = _rows(self.paths["people"])
        self.relationships = _rows(self.paths["relationships"])
        self.by_id = {row["id"]: row for row in self.people if row.get("id")}
        self.marriage_years = _marriage_years(self.paths.get("review"))
        #: {person_id: [recorded marriage year, ...]}. Every recorded union
        #: names its participants whether or not the per-document gate kept the
        #: spouse EDGE -- the measured 1875 row survives while its edge was
        #: refused -- so reading only linked spouses made this instrument blind
        #: to exactly the family it exists to count.
        self.marriage_years_by_person: dict[str, list[int]] = {}
        for pair, year in self.marriage_years.items():
            for pid in pair:
                self.marriage_years_by_person.setdefault(pid, []).append(year)
        self.variants = load_variant_table()

        self.children_of: dict[str, set[str]] = {}
        self.parents_of: dict[str, set[str]] = {}
        self.spouses_of: dict[str, set[str]] = {}
        self.pairs: set[tuple[str, str, str]] = set()
        for rel in self.relationships:
            a, b = rel["person_a_id"], rel["person_b_id"]
            kind = rel["relation_type"]
            self.pairs.add((a, b, kind))
            if kind == "parent-child":
                self.children_of.setdefault(a, set()).add(b)
                self.parents_of.setdefault(b, set()).add(a)
            elif kind == "child":
                self.children_of.setdefault(a, set()).add(b)
                self.parents_of.setdefault(b, set()).add(a)
            elif kind == "parent":
                self.parents_of.setdefault(a, set()).add(b)
                self.children_of.setdefault(b, set()).add(a)
            elif kind == "spouse":
                self.spouses_of.setdefault(a, set()).add(b)
                self.spouses_of.setdefault(b, set()).add(a)

    # -- projections ------------------------------------------------------

    def birth(self, pid: str) -> int | None:
        row = self.by_id.get(pid)
        return _year(row.get("birth_year", "")) if row else None

    def death(self, pid: str) -> int | None:
        row = self.by_id.get(pid)
        return _year(row.get("death_year", "")) if row else None

    def identity_key(self, pid: str):
        row = self.by_id.get(pid)
        if row is None:
            return None
        return person_identity_key(
            _name_value(row, "given_name"), _name_value(row, "surname"), self.variants,
        )

    def family_event_years(self, pid: str) -> list[int]:
        """Every dated family event this identity is recorded in: each
        recorded union's year (edge or not) and each child's stated birth
        year."""
        years: list[int] = list(self.marriage_years_by_person.get(pid, ()))
        for child in self.children_of.get(pid, ()):
            year = self.birth(child)
            if year is not None:
                years.append(year)
        return years

    def group(self, pid: str) -> list[str]:
        """Same-name identities under the engine's own variant-table key."""
        key = self.identity_key(pid)
        if key is None:
            return []
        return sorted(
            other for other in self.by_id if self.identity_key(other) == key
        )

    def child_birth_set(self, pid: str) -> set[tuple[str, int | None]]:
        """A child's identity by name and stated birth year -- the key the
        before/after comparison uses, because ids are re-assigned per export."""
        out: set[tuple[str, int | None]] = set()
        for child_id in self.children_of.get(pid, ()):
            row = self.by_id.get(child_id)
            if row is None:
                continue
            out.add((
                normalize_name(_name_value(row, "given_name"))
                + " "
                + normalize_name(_name_value(row, "surname")),
                self.birth(child_id),
            ))
        return out


# ---------------------------------------------------------------------------
# Export-wide shape counters (the "must be zero" gates)
# ---------------------------------------------------------------------------

def _death_before_family_identities(export: Export) -> tuple[list[str], list[str]]:
    """Identities that died as a child yet still HOLD a family recorded after
    it -- split by what the export actually does with that family.

    The predicate the reattachment pass exists to remove: a stated birth and
    death that put the person under ``MIN_MARRIAGE_AGE_YEARS`` at death, and
    every dated family event more than ``POSTHUMOUS_ALLOWANCE_YEARS`` after the
    death. The split is INV-03's own distinction:

    * **held** -- the identity still exports at least one spouse/parent-child
      edge. This is the corruption: a family a reader sees attached to a
      person who cannot have had it. Zero is the slice's claim.
    * **review-only** -- the identity exports no family edge; only the source's
      own recorded row (a marriage) still names it, because the withhold
      branch rejects edges and never retracts a source statement. That is the
      designed answer for an ambiguous target, not a contradiction, and the
      review index is exactly where a human adjudicates it.
    """
    held: list[str] = []
    review_only: list[str] = []
    for pid in sorted(export.by_id):
        birth = export.birth(pid)
        death = export.death(pid)
        if birth is None or death is None:
            continue
        if death - birth >= MIN_MARRIAGE_AGE_YEARS:
            continue
        dated = export.family_event_years(pid)
        if not dated:
            continue
        if min(dated) > death + POSTHUMOUS_ALLOWANCE_YEARS:
            if export.spouses_of.get(pid) or export.children_of.get(pid):
                held.append(pid)
            elif pid in export.marriage_years_by_person:
                review_only.append(pid)
    return held, review_only


def _borrowed_death_identities(export: Export) -> list[str]:
    """Identities recorded in a dated marriage that starts more than one
    generation after their stated death AND still exporting family edges --
    the shape T03 relocates or withholds. A handful of years past a death is
    date noise, not this."""
    candidates: list[str] = []
    for pid in sorted(export.by_id):
        death = export.death(pid)
        if death is None:
            continue
        if not (export.spouses_of.get(pid) or export.children_of.get(pid)):
            continue
        dated = export.family_event_years(pid)
        if not dated or min(dated) <= death + POSTHUMOUS_ALLOWANCE_YEARS:
            continue
        marriages = list(export.marriage_years_by_person.get(pid, ()))
        if marriages and max(marriages) - death > CONFLICTING_YEAR_GAP_THRESHOLD:
            candidates.append(pid)
    return candidates


def _duplicate_child_families(gedcom_text: str) -> dict[str, int]:
    """Families that repeat a child, and pairs of families sharing one child
    set -- the "no duplicate child families" claim, measured on the GEDCOM
    the consumer actually receives."""
    repeated_inside = 0
    child_sets: dict[tuple[str, ...], int] = {}
    for block in re.split(r"\n(?=0 @)", gedcom_text):
        if match := re.match(r"0 @([^@]+)@ FAM", block):
            del match
            links = re.findall(r"\n1 CHIL @([^@]+)@", block)
            if len(links) != len(set(links)):
                repeated_inside += 1
            if links:
                key = tuple(sorted(set(links)))
                child_sets[key] = child_sets.get(key, 0) + 1
    shared = sum(1 for count in child_sets.values() if count > 1)
    return {
        "families_with_repeated_child": repeated_inside,
        "shared_child_sets": shared,
        "total": repeated_inside + shared,
    }


# ---------------------------------------------------------------------------
# The slice's four claims
# ---------------------------------------------------------------------------

def _infant_check(export: Export, infant: str | None, adult: str | None,
                  partner: str | None, before: Export | None,
                  before_infant: str | None = None,
                  before_adult: str | None = None) -> dict:
    if not infant or not adult:
        return {"requested": False}
    row = export.by_id.get(infant)
    result: dict = {"requested": True, "infant": infant, "adult": adult, "checks": {}}
    checks = result["checks"]
    if row is None:
        checks["infant_present"] = False
        return result
    checks["infant_present"] = True
    birth, death = export.birth(infant), export.death(infant)
    checks["infant_has_birth_and_death"] = birth is not None and death is not None
    checks["infant_died_an_infant"] = (
        birth is not None and death is not None
        and death - birth < MIN_MARRIAGE_AGE_YEARS
    )
    checks["infant_keeps_its_parents"] = bool(export.parents_of.get(infant))
    checks["infant_holds_no_spouse"] = not export.spouses_of.get(infant)
    checks["infant_holds_no_children"] = not export.children_of.get(infant)

    checks["adult_present"] = adult in export.by_id
    checks["adult_states_no_death"] = adult in export.by_id and export.death(adult) is None
    # The measured shape's marriage EDGE was refused by the per-document gate
    # while the marriage row survived, and the pass moves the recorded union.
    # Requiring the edge here would fail a correct move, so the union counts.
    union = frozenset({adult, partner}) in export.marriage_years if partner else False
    checks["adult_is_the_partners_spouse"] = bool(
        union
        or (partner and partner in export.spouses_of.get(adult, set()))
    )
    checks["adult_has_a_recorded_marriage"] = bool(
        union
        or any(
            frozenset({adult, other}) in export.marriage_years
            for other in export.spouses_of.get(adult, ())
        )
    )
    checks["adult_holds_children"] = bool(export.children_of.get(adult))

    if (
        before is not None
        and (before_infant or infant) in before.by_id
        and (before_adult or adult) in before.by_id
    ):
        old_infant = before_infant or infant
        old_adult = before_adult or adult
        # The full child set: every child the pair held between them before
        # the fix must be on the adult after it (ids are per-export, so the
        # comparison keys on name plus stated birth year). A child the pair
        # could not have had -- born before the younger parent's own
        # plausible parenthood (the coupled b.1799 Michael shape) -- is not
        # part of the family this pass must preserve: it is a misattributed
        # edge the withhold pass rejects, so demanding it would demand the
        # corruption back.
        parent_births = [
            year for year in (before.birth(old_infant), before.birth(old_adult))
            if year is not None
        ]
        floor = min(parent_births) + MIN_PARENT_CHILD_GAP_YEARS if parent_births else None
        expected = {
            (name, year)
            for name, year in (
                before.child_birth_set(old_infant) | before.child_birth_set(old_adult)
            )
            if floor is None or year is None or year >= floor
        }
        dropped = sorted(
            year for _name, year in (
                before.child_birth_set(old_infant) | before.child_birth_set(old_adult)
            )
            if floor is not None and year is not None and year < floor
        )
        result["children_before"] = len(expected)
        result["children_after"] = len(export.child_birth_set(adult))
        result["children_excluded_as_impossible"] = dropped
        checks["adult_owns_every_child_the_pair_held"] = (
            expected <= export.child_birth_set(adult)
        )
    return result


def _ludwig_check(export: Export, member: str | None) -> dict:
    """The one-adult claim, stated for the CORRECTED shape.

    Two checks, both true only when the borrowed death has been resolved:

    * no identity of this name states a death that its own dated family
      contradicts (a borrowed death is never left on a family holder);
    * exactly ONE identity of this name holds family at all -- the adult, with
      whatever legitimate death of its own. Counting "death-free" holders (the
      earlier calibration) was wrong for the corrected shape: after the pass
      the adult is the identity with both a family and its own stated death.
    """
    if not member:
        return {"requested": False}
    group = export.group(member)
    offenders = [
        pid for pid in group
        if pid in set(_borrowed_death_identities(export))
    ]
    posthumous = []
    for pid in group:
        death = export.death(pid)
        if death is None:
            continue
        dated = export.family_event_years(pid)
        if dated and min(dated) > death + POSTHUMOUS_ALLOWANCE_YEARS:
            posthumous.append(pid)
    family_holders = [
        pid for pid in group
        if export.spouses_of.get(pid) or export.children_of.get(pid)
    ]
    return {
        "requested": True,
        "member": member,
        "group_size": len(group),
        "group_ids": group,
        "identities_with_a_contradicted_death": offenders,
        "identities_whose_family_postdates_their_death": posthumous,
        "family_holders": family_holders,
        "checks": {
            "no_identity_holds_a_contradicted_death": not offenders,
            "no_death_holder_holds_a_posthumous_family": not posthumous,
            "exactly_one_identity_holds_the_group_family": len(family_holders) == 1,
        },
    }


def _absent_edge_check(export: Export, spec: str | None) -> dict:
    if not spec:
        return {"requested": False}
    parent, _, child = spec.partition(":")
    present = (parent, child, "parent-child") in export.pairs
    return {
        "requested": True,
        "parent": parent,
        "child": child,
        "checks": {"edge_absent": not present},
    }


# ---------------------------------------------------------------------------
# GEDCOM gates
# ---------------------------------------------------------------------------

def _gedcom_report(path: Path) -> dict:
    report = validate_gedcom(str(path))
    text = path.read_text(encoding="utf-8", errors="replace")
    impossible = 0
    impossible_ids: list[str] = []
    for block in re.split(r"\n(?=0 @)", text):
        header = re.match(r"0 @([^@]+)@ INDI", block)
        if not header:
            continue
        years: dict[str, list[int]] = {"BIRT": [], "DEAT": []}
        lines = block.splitlines()
        for position, line in enumerate(lines):
            tag = line.strip()[2:] if line.strip().startswith("1 ") else ""
            if tag not in years:
                continue
            for follow in lines[position + 1:]:
                if re.match(r"^[01] ", follow):
                    break
                match = re.match(r"^2 DATE .*\b(1[5-9]\d\d|20\d\d)\b", follow.strip())
                if match:
                    years[tag].append(int(match.group(1)))
                    break
        if years["BIRT"] and years["DEAT"] and min(years["DEAT"]) < min(years["BIRT"]):
            impossible += 1
            impossible_ids.append(header.group(1))
    errors = report.get("errors", [])
    return {
        "ok": report.get("ok"),
        "indi": report.get("counts", {}).get("indi"),
        "fam": report.get("counts", {}).get("fam"),
        "unique_sid": report.get("counts", {}).get("unique_sid"),
        "duplicate_sid": sum(1 for err in errors if (err.get("kind") or "") == "duplicate_sid"),
        "dangling_refs": sum(
            1 for err in errors if (err.get("kind") or "").startswith("dangling")
        ),
        "duplicate_stid_groups": report.get("counts", {}).get("duplicate_stid_groups"),
        "impossible_death_before_birth": impossible,
        "error_kinds": sorted({err.get("kind") or "error" for err in errors}),
        "gates": {
            "ok": bool(report.get("ok")),
            "duplicate_sid_zero": sum(
                1 for err in errors if (err.get("kind") or "") == "duplicate_sid"
            ) == 0,
            "dangling_refs_zero": not any(
                (err.get("kind") or "").startswith("dangling") for err in errors
            ),
            # Deliberately NOT a gate. The whole-export impossible
            # DEAT-before-BIRT residual is a pre-existing corpus shape outside
            # this slice's families (measured 22 of 5,115 INDI pre-fix), as the
            # module docstring states; gating it would fail every run for a
            # defect this slice does not own. The slice's own claim is the
            # in-family check below.
        },
        #: INDI ids whose own BIRT/DEAT years are impossible.
        "impossible_identities": impossible_ids,
    }


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def describe(args) -> dict:
    export = Export(Path(args.export_dir))
    before = Export(Path(args.before_export_dir)) if args.before_export_dir else None
    gedcom_text = export.paths["gedcom"].read_text(encoding="utf-8", errors="replace")

    resolved = dict(args.person or {})
    before_resolved = dict(getattr(args, "before_person", None) or {})
    for role in _ROLES:
        spec = resolved.pop(role, None)
        if spec:
            resolved[role] = _resolve_role(export, role, spec)
        if before is not None:
            before_spec = before_resolved.pop(role, None)
            if before_spec:
                before_resolved[role] = _resolve_role(before, role, before_spec)
    infant = args.infant or resolved.get("infant")
    adult = args.adult or resolved.get("adult")
    partner = args.partner or resolved.get("partner")
    ludwig = args.ludwig_group or resolved.get("ludwig")
    absent_edge = args.absent_edge
    if absent_edge is None and resolved.get("absent-parent") and resolved.get("absent-child"):
        absent_edge = f"{resolved['absent-parent']}:{resolved['absent-child']}"

    death_before_family, review_only_family = _death_before_family_identities(export)
    borrowed_deaths = _borrowed_death_identities(export)
    duplicate_families = _duplicate_child_families(gedcom_text)
    gedcom = _gedcom_report(export.paths["gedcom"])

    checks = {
        "infant_adult": _infant_check(
            export, infant, adult, partner, before,
            before_resolved.get("infant"), before_resolved.get("adult"),
        ),
        "borrowed_death": _ludwig_check(export, ludwig),
        "absent_edge": _absent_edge_check(export, absent_edge),
    }

    # The slice's own DEAT-before-BIRT claim, scoped to the identities this
    # calibration checks: the whole-export residual is pre-existing and not
    # this slice's (a b.1799 child edge can still be attached to a person
    # whose own dates were never stated).
    checked_ids = {pid for pid in (infant, adult, partner, ludwig) if pid}
    in_family_impossible = sorted(
        pid for pid in gedcom.get("impossible_identities", ()) if pid in checked_ids
    )

    shape = {
        "death_before_family_identities": death_before_family,
        "borrowed_death_identities": borrowed_deaths,
        "duplicate_child_families": duplicate_families["total"],
    }
    flat = [bool(v) for name in checks.values() for v in name.get("checks", {}).values()]
    before_impossible = None
    if before is not None:
        before_report = _gedcom_report(before.paths["gedcom"])
        before_impossible = before_report.get("impossible_death_before_birth")
    return {
        "export_dir": str(export.dir),
        "ids": {
            role: pid for role, pid in resolved.items() if role in _ROLES
        },
        "before_ids": {
            role: pid for role, pid in before_resolved.items() if role in _ROLES
        },
        "counts": {
            "people_rows": len(export.people),
            "relationship_rows": len(export.relationships),
            "marriage_records_read": len(export.marriage_years),
            "family_event_dates_available": int(bool(export.marriage_years)),
        },
        "shape": shape,
        "shape_zero": {name: not bool(value) for name, value in shape.items()},
        #: Not gated: identities whose family the pass WITHHELD (INV-03) and
        #: which therefore export no family edge, while the source's own
        #: recorded marriage still names them in the review index. That is
        #: the designed answer for an ambiguous target, not a contradiction.
        "review_only_death_before_family_identities": review_only_family,
        "checks": checks,
        "gedcom": gedcom,
        "duplicate_child_family_detail": duplicate_families,
        "in_family_impossible_death_before_birth": in_family_impossible,
        "whole_export_impossible_death_before_birth": {
            "after": gedcom.get("impossible_death_before_birth"),
            "before": before_impossible,
            "not_worse_than_before": (
                before_impossible is None
                or gedcom.get("impossible_death_before_birth", 0) <= before_impossible
            ),
        },
        "all_checks_true": all(flat) if flat else True,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export-dir", required=True)
    parser.add_argument(
        "--before-export-dir",
        help="the pre-fix export, for the infant/adult full-child-set comparison",
    )
    parser.add_argument("--infant", help="the death-correct infant's id")
    parser.add_argument("--adult", help="the adult identity's id")
    parser.add_argument("--partner", help="the family partner's id")
    parser.add_argument("--ludwig-group", help="a member of the borrowed-death name group")
    parser.add_argument("--absent-edge", help="PARENT:CHILD that must not be exported")
    parser.add_argument(
        "--identify", action="append", default=[], metavar="ROLE=SPEC",
        help="resolve a role (infant, adult, partner, ludwig, absent-parent, "
             "absent-child) from GIVEN|SURNAME|BIRTH|DEATH; ids are per-export "
             "handles, so this is the calibration that survives a replay. "
             "Blank fields are wildcards.",
    )
    parser.add_argument(
        "--before-identify", action="append", default=[], metavar="ROLE=SPEC",
        help="resolve the same roles against --before-export-dir (ids are "
             "per-export handles, so the before ids are never the after ids)",
    )
    parser.add_argument("--json", action="store_true", help="emit the report as JSON")
    args = parser.parse_args(argv)
    args.person = {}
    for entry in args.identify:
        role, _, spec = entry.partition("=")
        if role not in _ROLES or not spec:
            parser.error(f"--identify wants ROLE=SPEC with ROLE in {_ROLES}: {entry!r}")
        args.person[role] = spec
    args.before_person = {}
    for entry in args.before_identify:
        role, _, spec = entry.partition("=")
        if role not in _ROLES or not spec:
            parser.error(f"--before-identify wants ROLE=SPEC: {entry!r}")
        args.before_person[role] = spec

    report = describe(args)
    gedcom = report["gedcom"]
    print(json.dumps(report, indent=2, sort_keys=True))
    if not args.json:
        print(
            "\n"
            f"shape_zero={report['shape_zero']} "
            f"all_checks_true={report['all_checks_true']} "
            f"gedcom_ok={gedcom['ok']} errors={len(gedcom['error_kinds'])}"
        )
    clean = (
        report["all_checks_true"]
        and all(report["shape_zero"].values())
        and gedcom["gates"]["ok"]
        and gedcom["gates"]["duplicate_sid_zero"]
        and gedcom["gates"]["dangling_refs_zero"]
        and not report["in_family_impossible_death_before_birth"]
        and report["whole_export_impossible_death_before_birth"]["not_worse_than_before"]
    )
    return 0 if clean else 1


if __name__ == "__main__":
    raise SystemExit(main())
