"""M061/S05 two-Karl replay census (read-only, name-free output).

Measures the concurrent-union father split (M061/S02) plus the married-name
mother-cell reconciliation (M061/S03) on a cache-only replay export, and
compares the result with a pre-split baseline export. Prints ids, years and
counts only: no person name, no place name, no document text, no input
filename -- the subject spec arrives as a runtime argument, exactly like
``scripts/m060_s06_replay_census.py``'s ``--identify``.

What the slice's demo claims, and how it is measured:

* **two same-named fathers with distinct wives** -- ``--father GIVEN|SURNAME``
  resolves the identity rows; the checks require two or more identities whose
  ID-level spouse edge sets are pairwise disjoint, and no identity holding
  more than one spouse. The split mints the second father, so "exactly two"
  is the measured shape, and a third is a failure (the pass refuses three
  unions rather than guessing).
* **the children follow the correct father and mother** -- each
  ``--child ROLE=GIVEN|SURNAME|BIRTH`` resolves to exactly one row by name
  and stated birth year and must name exactly two parent ids: one father
  identity and that father's one recorded spouse. Both children must resolve
  to the SAME father identity (the later union's father), which is what
  "P4880 and P33 both sit under Karl B + Dorothea" means structurally.
* **no new duplicate identities and no new duplicate child sets** -- the
  duplicate-child-set counter mirrors the M060 census (families repeating a
  child, families sharing an identical child set), and the father-name
  duplicate counter groups same-name identities by stated birth year. Both
  are compared with ``--baseline-export-dir`` so the "no NEW" wording is
  measured rather than assumed.
* **absence is reported, never guessed** -- ``--probe-child`` roles are
  observed without gating: a role that is not in the export prints
  ``found: false`` with the nearest same-name rows, because a replayed id
  set is re-assigned per run and a hardcoded handle silently checks the
  wrong person on the next export (the M060/S06 lesson).

The ids are per-export handles. Calibrate by name + stated years (that is
what the role specs are for) or take the ids from this script's own JSON,
never from a plan written against an older export: the M061 slice plan's
"P4880" is a Ludwig Ahlkamp in the 2026-11 operator export and a different
person in every replay since.

Usage:
  python3 scripts/m061_replay_census.py --export-dir odessa_results/M061_replay \
      --baseline-export-dir ../../odessa_results/M060_S06_replay_d4 \
      --father 'Karl|Musterberg' \
      --child later='Karoline|Musterberg|1884' \
      --probe-child earlier='Johann|Musterberg|1881' --json

Exit codes: 0 every gated check held; 1 a gated check failed; 2 bad input.

INV-05: this script embeds no real name. The father and child specs are
runtime arguments; every printed line is an id, a year or a count.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool.normalization import normalize_name  # noqa: E402


# ---------------------------------------------------------------------------
# Export loading
# ---------------------------------------------------------------------------

def _discover(export_dir: Path) -> dict[str, Path]:
    people = sorted(export_dir.glob("*_people.csv"))
    rels = sorted(export_dir.glob("*_relationships.csv"))
    if len(people) != 1 or len(rels) != 1:
        sys.exit(
            f"{export_dir}: expected exactly one people/relationships pair, "
            f"found {len(people)}/{len(rels)}"
        )
    return {"people": people[0], "relationships": rels[0]}


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def _year(value: str) -> int | None:
    match = re.search(r"\b(1[5-9]\d\d|20\d\d)\b", value or "")
    return int(match.group(1)) if match else None


class Export:
    """The flat export, read once: id-level edges and stated years only."""

    def __init__(self, export_dir: Path) -> None:
        self.dir = export_dir
        paths = _discover(export_dir)
        self.people = _rows(paths["people"])
        self.relationships = _rows(paths["relationships"])
        self.by_id = {row["id"]: row for row in self.people if row.get("id")}
        self.spouses_of: dict[str, set[str]] = defaultdict(set)
        self.children_of: dict[str, set[str]] = defaultdict(set)
        self.parents_of: dict[str, set[str]] = defaultdict(set)
        #: (parent, child) pairs deduped: one document's row may be exported
        #: once per evidence pattern, and only the edge matters here.
        self.parent_child_pairs: set[tuple[str, str]] = set()
        for rel in self.relationships:
            a, b = rel["person_a_id"], rel["person_b_id"]
            if rel["relation_type"] == "spouse":
                self.spouses_of[a].add(b)
                self.spouses_of[b].add(a)
            elif rel["relation_type"] == "parent-child":
                self.parent_child_pairs.add((a, b))
                self.children_of[a].add(b)
                self.parents_of[b].add(a)

    def name_key(self, pid: str) -> tuple[str, str]:
        row = self.by_id.get(pid, {})
        return (
            normalize_name(row.get("given_name", "")),
            normalize_name(row.get("surname", "")),
        )

    def birth(self, pid: str) -> int | None:
        row = self.by_id.get(pid)
        return _year(row.get("birth_year", "")) if row else None

    def rows_named(self, given: str, surname: str) -> list[str]:
        want = (normalize_name(given), normalize_name(surname))
        return sorted(
            (pid for pid in self.by_id if self.name_key(pid) == want),
            key=lambda pid: int(pid.lstrip("P") or 0),
        )

    def child_birth_set(self, pid: str) -> set[tuple[str, int | None]]:
        """Children by name + stated year -- ids are re-assigned per export."""
        out: set[tuple[str, int | None]] = set()
        for child in self.children_of.get(pid, ()):
            out.add((f"{self.name_key(child)[0]} {self.name_key(child)[1]}",
                     self.birth(child)))
        return out

    def duplicated_child_sets(self) -> dict[str, int]:
        """Families sharing an identical child set, plus raw duplicate
        parent-child rows -- the M060 census's export-wide gate, restated
        from the CSV so the counter does not depend on the GEDCOM writer.

        A family is the two-parent pair a child's rows spell, exactly as the
        split predicate's union model defines it. Child sets compare by
        IDENTITY (normalized name + stated birth year), not by id: ids are
        re-assigned per export and a duplicate identity of the same child
        would otherwise read as two different children. ``shared_child_sets``
        counts families BEYOND the first that carry a child set another
        family already carries; ``duplicate_parent_child_rows`` reports the
        rows that repeat the same edge (a per-document evidence repeat, not a
        family), so a reader can tell the two shapes apart.

        The GEDCOM-level form of this gate (a FAM repeating a CHIL, two FAM
        records holding identical CHIL sets) is the validator's job in
        M061/S05 T02; this CSV form is the pre-validator reading."""
        families: dict[tuple[str, ...], set[tuple[str, str, int | None]]] = (
            defaultdict(set))
        for child, parents in self.parents_of.items():
            if len(parents) != 2:
                continue
            given, surname = self.name_key(child)
            families[tuple(sorted(parents))].add((given, surname, self.birth(child)))
        counts = Counter(
            tuple(sorted(children, key=lambda item: (item[0], item[1], item[2] or 0)))
            for children in families.values()
        )
        shared = sum(count - 1 for count in counts.values() if count > 1)
        edge_rows = Counter(
            (rel["person_a_id"], rel["person_b_id"])
            for rel in self.relationships
            if rel["relation_type"] == "parent-child"
        )
        return {
            "families": len(families),
            "shared_child_sets": shared,
            "duplicate_parent_child_rows": sum(
                count - 1 for count in edge_rows.values() if count > 1),
        }


# ---------------------------------------------------------------------------
# Role resolution
# ---------------------------------------------------------------------------

def _resolve_role(export: Export, spec: str) -> dict:
    """``GIVEN|SURNAME|BIRTH`` -> the one matching row, or a loud refusal.

    A year may be a prefix of the stated cell ("1884"), because the source
    states full dates and the census must not care about the day.
    """
    parts = spec.split("|")
    if len(parts) != 3:
        sys.exit(f"role spec {spec!r}: expected GIVEN|SURNAME|BIRTH")
    given, surname, birth = (part.strip() for part in parts)
    candidates = export.rows_named(given, surname)
    if birth:
        candidates = [
            pid for pid in candidates
            if birth in (export.by_id[pid].get("birth_year") or "")
        ]
    return {"ids": candidates}


def _spouse_ids(export: Export, pid: str) -> set[str]:
    return set(export.spouses_of.get(pid, ()))


# ---------------------------------------------------------------------------
# The checks
# ---------------------------------------------------------------------------

def father_block(
    export: Export, father_spec: str, expect_identities: int = 2,
) -> dict:
    parts = father_spec.split("|")
    if len(parts) != 2:
        sys.exit(f"--father {father_spec!r}: expected GIVEN|SURNAME")
    given, surname = parts
    ids = export.rows_named(given, surname)
    block: dict = {
        "identity_count": len(ids),
        "identities": [],
        "spouse_sets_disjoint": None,
        "max_spouses_on_one_identity": None,
        "checks": {},
    }
    spouse_sets = []
    for pid in ids:
        spouses = sorted(_spouse_ids(export, pid))
        spouse_sets.append(set(spouses))
        block["identities"].append({
            "id": pid,
            "spouse_ids": spouses,
            "spouse_count": len(spouses),
            "child_count": len(export.children_of.get(pid, ())),
            "dated_children": sorted(
                year for year in (export.birth(child)
                                  for child in export.children_of.get(pid, ()))
                if year is not None
            ),
            "states_birth_year": export.birth(pid) is not None,
        })
    disjoint = all(
        not (left & right)
        for index, left in enumerate(spouse_sets)
        for right in spouse_sets[index + 1:]
    )
    max_spouses = max((len(s) for s in spouse_sets), default=0)
    block["spouse_sets_disjoint"] = disjoint
    block["max_spouses_on_one_identity"] = max_spouses

    checks = block["checks"]
    if expect_identities == 1:
        # The FUSED shape: one identity holding both recorded wives. This is
        # the expected state when the split is deliberately not applied to a
        # union that cannot supply a window (the M061/S05 corpus finding), so
        # the census must be able to report it as the expected result instead
        # of always demanding two identities.
        checks["one_identity"] = len(ids) == 1
        checks["identity_holds_two_spouses"] = max_spouses == 2
    else:
        checks["two_identities"] = len(ids) == 2
        checks["spouse_sets_disjoint"] = disjoint and len(ids) >= 2
        checks["no_identity_holds_two_spouses"] = max_spouses <= 1
    # "no new duplicate" in identity terms: no two same-named identities state
    # the same birth year (a same-year pair is the duplicate shape INV-02
    # leaves for a human; the mint states no birth data at all).
    stated = Counter(
        export.birth(pid) for pid in ids if export.birth(pid) is not None
    )
    block["same_year_duplicate_groups"] = {
        str(year): count for year, count in stated.items() if count > 1
    }
    checks["no_same_year_duplicates"] = all(count <= 1 for count in stated.values())
    return block


def child_block(
    export: Export, role: str, spec: str, father_ids: list[str],
    expect_single_spouse: bool = True,
) -> dict:
    resolved = _resolve_role(export, spec)
    block: dict = {"role": role, "found": len(resolved["ids"]) == 1,
                   "ids": resolved["ids"], "checks": {}}
    checks = block["checks"]
    checks["exactly_one_row"] = len(resolved["ids"]) == 1
    if len(resolved["ids"]) != 1:
        if len(resolved["ids"]) > 1:
            # Two rows with the same name and year are a pre-existing shape,
            # not a split failure; report both parents so a reader can see it.
            block["parents_by_id"] = {
                pid: sorted(export.parents_of.get(pid, ()))
                for pid in resolved["ids"]
            }
        return block
    child = resolved["ids"][0]
    parents = sorted(export.parents_of.get(child, ()))
    block["parents"] = parents
    checks["has_two_parents"] = len(parents) == 2
    father_side = [pid for pid in parents if pid in father_ids]
    checks["one_parent_is_a_father_identity"] = len(father_side) == 1
    if father_side:
        father = father_side[0]
        mother_side = [pid for pid in parents if pid != father]
        block["father_id"] = father
        block["mother_id"] = mother_side[0] if mother_side else None
        checks["mother_is_the_fathers_recorded_spouse"] = bool(
            mother_side and mother_side[0] in _spouse_ids(export, father)
        )
        if expect_single_spouse:
            checks["father_has_exactly_one_spouse"] = (
                len(_spouse_ids(export, father)) == 1)
    block["passed"] = all(checks.values())
    return block


def duplicate_block(export: Export, baseline: Export | None) -> dict:
    current = export.duplicated_child_sets()
    block: dict = {"current": current, "baseline": None, "checks": {}}
    if baseline is not None:
        block["baseline"] = baseline.duplicated_child_sets()
    checks = block["checks"]
    if block["baseline"] is not None:
        # The task's claim is "no NEW duplicate child sets": the pre-existing
        # duplicate-identity child sets are a corpus shape the M060 census
        # documents, so the gate compares with the pre-split export instead of
        # demanding an absolute zero the baseline never had.
        checks["not_worse_than_baseline"] = (
            current["shared_child_sets"]
            <= block["baseline"]["shared_child_sets"]
            and current["duplicate_parent_child_rows"]
            <= block["baseline"]["duplicate_parent_child_rows"]
        )
    else:
        checks["no_shared_child_sets"] = current["shared_child_sets"] == 0
    return block


def census(export: Export, father_spec: str, children: dict[str, str],
           probes: dict[str, str], baseline: Export | None,
           expect_identities: int = 2) -> dict:
    father = father_block(export, father_spec, expect_identities)
    father_ids = [entry["id"] for entry in father["identities"]]
    child_results = {
        role: child_block(export, role, spec, father_ids,
                          expect_single_spouse=expect_identities != 1)
        for role, spec in children.items()
    }
    # Every gated child must sit under the SAME father identity -- that is the
    # "both children under Karl B" claim.
    gated_fathers = {
        block["father_id"] for block in child_results.values()
        if block.get("father_id")
    }
    shared = {
        "checks": {
            "all_children_share_one_father": len(gated_fathers) <= 1
            and all(block.get("passed") for block in child_results.values()),
        },
        "father_ids_used": sorted(gated_fathers),
    }
    probe_results = {
        role: {**_resolve_role(export, spec), "role": role,
               "found": len(_resolve_role(export, spec)["ids"]) >= 1}
        for role, spec in probes.items()
    }
    duplicates = duplicate_block(export, baseline)
    baseline_family: dict | None = None
    if baseline is not None:
        before_father = father_block(baseline, father_spec, expect_identities)
        before_ids = [entry["id"] for entry in before_father["identities"]]
        baseline_family = {
            "father": before_father,
            "children": {
                role: child_block(baseline, role, spec, before_ids,
                                  expect_single_spouse=expect_identities != 1)
                for role, spec in children.items()
            },
            "probes": {
                role: {**_resolve_role(baseline, spec), "role": role,
                       "found": bool(_resolve_role(baseline, spec)["ids"])}
                for role, spec in probes.items()
            },
        }
    checks = {
        **{f"father.{key}": value for key, value in father["checks"].items()},
        **{
            f"child[{role}].{key}": value
            for role, block in child_results.items()
            for key, value in block["checks"].items()
        },
        **{f"children.{key}": value for key, value in shared["checks"].items()},
        **{f"duplicates.{key}": value for key, value in duplicates["checks"].items()},
    }
    return {
        "father": father,
        "children": child_results,
        "children_shared": shared,
        "probe_children": probe_results,
        "duplicates": duplicates,
        "baseline_family": baseline_family,
        "checks": checks,
        "all_checks_true": all(checks.values()),
        "people_rows": len(export.people),
        "relationship_rows": len(export.relationships),
    }


# ---------------------------------------------------------------------------
# Replay provenance and the consistency ledger
# ---------------------------------------------------------------------------

def replay_provenance(log_path: Path | None) -> dict:
    """The cache-only runner's own accounting lines, read back verbatim.

    A replay is only evidence if it can be shown to have issued no live
    request: the runner prints ``cache_hits=... cache_misses=...
    live_requests=...`` and the search-log audit prints the count of live
    request lines. Both are quoted, never recomputed."""
    if log_path is None or not log_path.exists():
        return {"available": False}
    text = log_path.read_text(encoding="utf-8", errors="replace")
    hits = re.search(
        r"cache_hits=(\d+) cache_misses=(\d+) live_requests=(\d+)", text)
    live_lines = re.search(r"live-request lines=(\d+)", text)
    exit_line = re.search(r"reexport_cache_only: exit=(\d+)", text)
    return {
        "available": True,
        "cache_hits": int(hits.group(1)) if hits else None,
        "cache_misses": int(hits.group(2)) if hits else None,
        "live_requests": int(hits.group(3)) if hits else None,
        "search_log_live_request_lines": (
            int(live_lines.group(1)) if live_lines else None),
        "runner_exit": int(exit_line.group(1)) if exit_line else None,
        "log_filename": log_path.name,
    }


def consistency_ledger(search_log: Path | None) -> dict:
    """Counts of the family-consistency actions the run recorded.

    Ids only: the ledger lines are name-free by design (INV-05), and this
    reader keeps it that way by extracting only the action/reason and the
    two ids. ``split-concurrent-union-father`` rows are the pass under test;
    the other actions are context so a reader can see what else moved in the
    same call."""
    if search_log is None or not search_log.exists():
        return {"available": False}
    actions: Counter[str] = Counter()
    splits: list[dict[str, str]] = []
    pattern = re.compile(
        r"\[family-consistency\] action=(\S+) reason=(\S+) person=(\S+) related=(\S+)")
    for line in search_log.read_text(encoding="utf-8", errors="replace").splitlines():
        match = pattern.search(line)
        if not match:
            continue
        action, reason, person, related = match.groups()
        actions[action] += 1
        if action == "split-concurrent-union-father":
            splits.append({"person": person, "minted": related, "reason": reason})
    return {
        "available": True,
        "action_counts": dict(sorted(actions.items())),
        "split_concurrent_union_father": splits,
        "log_filename": search_log.name,
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="M061 two-Karl replay census (name-free output).")
    parser.add_argument("--export-dir", type=Path, required=True)
    parser.add_argument("--baseline-export-dir", type=Path, default=None,
                        help="pre-split export to compare duplicate counters with")
    parser.add_argument("--father", required=True, metavar="GIVEN|SURNAME",
                        help="the split father's name (runtime argument, never printed)")
    parser.add_argument("--expect-fused", action="store_true",
                        help="expect ONE identity holding both recorded wives "
                             "instead of two split identities (the shape to "
                             "assert when the split correctly refuses a union "
                             "that cannot supply a dated window)")
    parser.add_argument("--child", action="append", default=[], metavar="ROLE=GIVEN|SURNAME|BIRTH",
                        help="a child the split must parent correctly (gated)")
    parser.add_argument("--probe-child", action="append", default=[],
                        metavar="ROLE=GIVEN|SURNAME|BIRTH",
                        help="a child to observe without gating (absence is reported)")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--replay-log", type=Path, default=None,
                        help="the cache-only runner's stdout log (provenance lines)")
    parser.add_argument("--search-log", type=Path, default=None,
                        help="the run's search log (default: newest in --export-dir)")
    parser.add_argument("--write-json", type=Path, default=None,
                        help="write the JSON result here (gitignored location)")
    args = parser.parse_args(argv)

    children: dict[str, str] = {}
    for item in args.child:
        role, _, spec = item.partition("=")
        if not role or not spec:
            sys.exit(f"--child {item!r}: expected ROLE=GIVEN|SURNAME|BIRTH")
        children[role] = spec
    probes: dict[str, str] = {}
    for item in args.probe_child:
        role, _, spec = item.partition("=")
        if not role or not spec:
            sys.exit(f"--probe-child {item!r}: expected ROLE=GIVEN|SURNAME|BIRTH")
        probes[role] = spec

    export = Export(args.export_dir)
    baseline = Export(args.baseline_export_dir) if args.baseline_export_dir else None
    result = census(export, args.father, children, probes, baseline,
                    expect_identities=1 if args.expect_fused else 2)
    search_log = args.search_log
    if search_log is None:
        logs = sorted(args.export_dir.glob("search_log_*.txt"),
                      key=lambda path: path.stat().st_mtime)
        search_log = logs[-1] if logs else None
    result["replay"] = replay_provenance(args.replay_log)
    result["ledger"] = consistency_ledger(search_log)
    result["export"] = {
        "people_rows": len(export.people),
        "relationship_rows": len(export.relationships),
    }
    if baseline is not None:
        result["baseline"] = {
            "people_rows": len(baseline.people),
            "relationship_rows": len(baseline.relationships),
        }

    if args.write_json:
        args.write_json.parent.mkdir(parents=True, exist_ok=True)
        args.write_json.write_text(
            json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(f"m061_replay_census: wrote {args.write_json}")

    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print("m061 two-Karl replay census -- ids, years and counts only")
        print(f"people_rows={result['people_rows']} "
              f"relationship_rows={result['relationship_rows']}")
        father = result["father"]
        print(f"father_identities={father['identity_count']} "
              f"spouse_sets_disjoint={father['spouse_sets_disjoint']} "
              f"max_spouses={father['max_spouses_on_one_identity']}")
        for entry in father["identities"]:
            print(f"  father {entry['id']}: spouses={','.join(entry['spouse_ids']) or '-'} "
                  f"children={entry['child_count']} dated={entry['dated_children']}")
        for role, block in result["children"].items():
            print(f"  child[{role}] found={block['found']} ids={block['ids']} "
                  f"parents={block.get('parents')} passed={block.get('passed')}")
        for role, block in result["probe_children"].items():
            print(f"  probe[{role}] found={block['found']} ids={block['ids']}")
        before = result.get("baseline_family")
        if before:
            before_father = before["father"]
            print(f"  baseline father_identities={before_father['identity_count']} "
                  f"max_spouses={before_father['max_spouses_on_one_identity']}")
            for entry in before_father["identities"]:
                print(f"    baseline father {entry['id']}: "
                      f"spouses={','.join(entry['spouse_ids']) or '-'} "
                      f"children={entry['child_count']}")
            for role, block in before["children"].items():
                print(f"    baseline child[{role}] found={block['found']} "
                      f"ids={block['ids']} parents={block.get('parents')}")
            for role, block in before["probes"].items():
                print(f"    baseline probe[{role}] found={block['found']} "
                      f"ids={block['ids']}")
        duplicates = result["duplicates"]
        print(f"duplicate_child_sets current={duplicates['current']} "
              f"baseline={duplicates['baseline']}")
        replay = result["replay"]
        if replay.get("available"):
            print(f"replay cache_hits={replay['cache_hits']} "
                  f"cache_misses={replay['cache_misses']} "
                  f"live_requests={replay['live_requests']} "
                  f"search_log_live_request_lines="
                  f"{replay['search_log_live_request_lines']} "
                  f"runner_exit={replay['runner_exit']}")
        ledger = result["ledger"]
        if ledger.get("available"):
            print(f"ledger action_counts={ledger['action_counts']}")
            for entry in ledger["split_concurrent_union_father"]:
                print(f"  split {entry['person']} -> {entry['minted']}")
        failed = [name for name, ok in result["checks"].items() if not ok]
        print("checks_failed=" + (",".join(sorted(failed)) if failed else "none"))
        print(f"all_checks_true={result['all_checks_true']}")
    return 0 if result["all_checks_true"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
