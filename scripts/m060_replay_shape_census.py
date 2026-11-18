"""M060/S05/T05 name-free replay shape census (read-only, no personal data).

Asserts the corrected three-node shape on a cache-only replay export and the
GEDCOM validator's objective checks. Prints counters and booleans only: no
person name, no place name, no document text, no input filename.

Gate (exit 0) = shape assertions + the GEDCOM validator's ``ok`` + zero
duplicate _SID errors + zero dangling refs + zero impossible death-before-
birth dates **inside the same-name group** + no family with a duplicate
child set (both a repeated CHIL reference in one FAM record and two FAM
records sharing an identical child set).

Two counters are reported but deliberately not gated, because they are
pre-existing corpus shapes outside this slice's claim and gating on them
would only pin an unrelated regression number:

* ``impossible_death_before_birth`` across the whole export -- measured at
  22 of 6,702 INDI on the pre-T04 export and 17 of 5,236 after the T04 fix
  (same rate), none of them one of the three same-name nodes;
* ``duplicate_stid_groups`` warnings -- allowed by the validator (a _STID
  is a provenance hint, not an identity key).

Usage: python3 scripts/m060_replay_shape_census.py --export-dir <export-dir>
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

#: The subject given name's two spellings, as a local group selector. The
#: surname is read off the export's depth-0 root row, never embedded here.
GIVEN_NAME_VARIANTS = {"johann", "johannes"}


def _discover(export_dir: Path) -> dict[str, Path]:
    found: dict[str, Path] = {}
    people = sorted(export_dir.glob("*_people.csv"))
    rels = sorted(export_dir.glob("*_relationships.csv"))
    geds = sorted(export_dir.glob("*.ged"))
    if len(people) != 1 or len(rels) != 1:
        sys.exit(f"expected exactly one people/relationships pair, found {len(people)}/{len(rels)}")
    found["people"] = people[0]
    found["relationships"] = rels[0]
    if not geds:
        sys.exit("no GEDCOM file in export dir")
    # the main export is the largest .ged (linked/extra files are smaller)
    found["gedcom"] = max(geds, key=lambda p: p.stat().st_size)
    return found


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _year(value: str) -> int | None:
    match = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", value or "")
    return int(match.group(1)) if match else None


def _names_in(value: str) -> list[str]:
    return [part.strip() for part in (value or "").replace(";", ",").split(",") if part.strip()]


def _event_year(block: str, tag: str) -> int | None:
    """The DATE year of the first level-1 ``tag`` event in an INDI block."""
    lines = block.splitlines()
    for position, line in enumerate(lines):
        if line.strip() != f"1 {tag}":
            continue
        for follow in lines[position + 1:]:
            if re.match(r"^[01] ", follow):
                break
            match = re.match(r"^2 DATE .*\b(1[5-9]\d\d|20\d\d)\b", follow.strip())
            if match:
                return int(match.group(1))
        return None
    return None


def describe(export_dir: Path) -> dict:
    paths = _discover(export_dir)
    people = _rows(paths["people"])
    rels = _rows(paths["relationships"])
    by_id = {row["id"]: row for row in people}

    # The same-name group: the subject's surname, given-name variants of the
    # subject's given name. The surname is read off the export's own depth-0
    # (root) row, so the script stays name-free by construction (INV-05):
    # no personal data is embedded here and none is printed -- only counts
    # and ids leave the process.
    roots = [row for row in people if (row.get("depth_discovered") or "").strip() == "0"]
    if len(roots) != 1:
        sys.exit(f"expected exactly one depth-0 root row, found {len(roots)}")
    surname = roots[0]["surname"].strip()
    given_variants = GIVEN_NAME_VARIANTS
    group = [
        row for row in people
        if row["surname"].strip() == surname
        and given_variants & {
            name.strip().lower() for name in _names_in(row["given_name"])
        }
    ]
    group_ids = {row["id"] for row in group}

    # Edges among group members, by type.
    children_of: dict[str, set[str]] = {}
    spouse_of: dict[str, set[str]] = {}
    for rel in rels:
        a, b = rel["person_a_id"], rel["person_b_id"]
        kind = rel["relation_type"]
        if kind == "parent-child":
            children_of.setdefault(a, set()).add(b)
        elif kind == "spouse":
            spouse_of.setdefault(a, set()).add(b)
            spouse_of.setdefault(b, set()).add(a)
        elif kind in ("child", "parent"):
            parent, child = (a, b) if kind == "child" else (b, a)
            children_of.setdefault(parent, set()).add(child)

    nodes = []
    for row in group:
        pid = row["id"]
        kids = sorted(children_of.get(pid, set()))
        # duplicate child names within one node's child set
        kid_names = [by_id[k]["given_name"] for k in kids if k in by_id]
        dup_kids = len(kid_names) - len(set(kid_names))
        nodes.append({
            "id": pid,
            "birth_year": _year(row["birth_year"]),
            "death_year": _year(row["death_year"]),
            "death_place_present": bool((row["death_place"] or "").strip()),
            "notes_present": bool((row["notes"] or "").strip()),
            "spouses": len(spouse_of.get(pid, set())),
            "children": len(kids),
            "duplicate_child_names": dup_kids,
            "spouse_row_present": bool((row["spouses"] or "").strip()),
            "other_given_names": len(_names_in(row["other_given_names"])),
        })

    # GEDCOM structural validation (read-only, from the module the CLI wraps).
    ged = validate_gedcom(str(paths["gedcom"]))
    errors = sorted({err.get("kind") or err.get("code") or "error" for err in ged.get("errors", [])})
    warnings = sorted({warn.get("kind") or warn.get("code") or "warning" for warn in ged.get("warnings", [])})

    # Impossible dates straight off the GEDCOM: a DEAT year before the BIRT
    # year of the same INDI record. Parsed tag-by-tag so an empty BIRT block
    # can never lend its DEAT date to the comparison.
    text = paths["gedcom"].read_text(encoding="utf-8", errors="replace")
    impossible_dates = 0
    impossible_dates_in_group = 0
    duplicate_child_sets = 0
    family_child_sets: dict[tuple[str, ...], int] = {}
    xref_to_people_id: dict[str, str] = {}
    stable_to_people_id = {row["stable_id"]: row["id"] for row in people}
    for block in re.split(r"\n(?=0 @)", text):
        birt = _event_year(block, "BIRT")
        deat = _event_year(block, "DEAT")
        indi = re.match(r"0 @([^@]+)@ INDI", block)
        if indi:
            sid = re.search(r"\n1 _SID\s+(\S+)", block)
            if sid:
                xref_to_people_id[indi.group(1)] = stable_to_people_id.get(
                    sid.group(1), ""
                )
        if birt and deat and deat < birt:
            impossible_dates += 1
            if indi and xref_to_people_id.get(indi.group(1)) in group_ids:
                impossible_dates_in_group += 1
        family = re.match(r"0 @([^@]+)@ FAM", block)
        if family:
            child_links = re.findall(r"\n1 CHIL @([^@]+)@", block)
            if len(child_links) != len(set(child_links)):
                duplicate_child_sets += 1
            if child_links:
                key = tuple(sorted(child_links))
                family_child_sets[key] = family_child_sets.get(key, 0) + 1
    duplicate_child_sets += sum(1 for n in family_child_sets.values() if n > 1)

    years = sorted(n["birth_year"] for n in nodes if n["birth_year"])
    return {
        "counts": {
            "people_rows": len(people),
            "relationship_rows": len(rels),
            "same_name_nodes": len(nodes),
        },
        "nodes": nodes,
        "shape": {
            "three_nodes": len(nodes) == 3,
            "birth_years_present": years == [1881, 1882, 1888],
            "exactly_one_1882": years.count(1882) == 1,
            "exactly_one_1888": years.count(1888) == 1,
            "exactly_one_1881": years.count(1881) == 1,
            "no_1861_death_on_1882": all(
                n["death_year"] != 1861 for n in nodes if n["birth_year"] == 1882
            ),
            "no_death_facts_on_1882": all(
                not n["death_place_present"] and n["death_year"] is None
                for n in nodes if n["birth_year"] == 1882
            ),
            "single_child_set_on_1882": all(
                n["duplicate_child_names"] == 0 for n in nodes if n["birth_year"] == 1882
            ),
            "1888_has_spouse_and_children": all(
                (n["spouses"] > 0 and n["children"] > 0) for n in nodes if n["birth_year"] == 1888
            ),
            "1881_isolated": all(
                n["spouses"] == 0 and n["children"] == 0 for n in nodes if n["birth_year"] == 1881
            ),
        },
        "gedcom": {
            "ok": ged.get("ok"),
            "indi": ged.get("counts", {}).get("indi"),
            "fam": ged.get("counts", {}).get("fam"),
            "unique_sid": ged.get("counts", {}).get("unique_sid"),
            "duplicate_stid_groups": ged.get("counts", {}).get("duplicate_stid_groups"),
            "duplicate_sid": sum(1 for err in ged.get("errors", [])
                                 if (err.get("kind") or "") == "duplicate_sid"),
            "dangling_refs": sum(
                1 for err in ged.get("errors", [])
                if (err.get("kind") or "").startswith("dangling")
            ),
            "impossible_death_before_birth": impossible_dates,
            "impossible_death_before_birth_in_same_name_group": impossible_dates_in_group,
            "families_with_duplicate_child_set": duplicate_child_sets,
            "error_kinds": errors,
            "warning_kinds": warnings,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export-dir", default="odessa_results")
    parser.add_argument("--json", action="store_true", help="emit the report as JSON")
    args = parser.parse_args()
    report = describe(Path(args.export_dir))
    checkable = [v for k, v in report["shape"].items()]
    ged = report["gedcom"]
    ged_clean = (
        bool(ged["ok"]) and ged["duplicate_sid"] == 0 and ged["dangling_refs"] == 0
        and ged["impossible_death_before_birth_in_same_name_group"] == 0
        and ged["families_with_duplicate_child_set"] == 0
    )
    shape_ok = all(checkable)
    print(json.dumps(report, indent=2, sort_keys=True))
    # --json is machine-readable only: a caller redirecting stdout gets one
    # JSON document. The human summary line is printed without it.
    if not args.json:
        print(f"\nshape_all_true={shape_ok} gedcom_clean={ged_clean}")
    return 0 if shape_ok and ged_clean else 1


if __name__ == "__main__":
    raise SystemExit(main())
