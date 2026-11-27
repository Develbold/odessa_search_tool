"""Name-free ambiguity census for the INV-02 conservative residuals (M070/S05).

The identity machinery deliberately leaves some same-name shapes undecided
(``docs/open_tasks.md`` sections 17 and 18). This script measures them instead
of force-merging them:

- **grandparent reconciliation** (section 17): the three ambiguity classes a
  family sheet's ``father:``/``mother:`` pair can fall into -- a same-surname
  couple (the father row's surname matches BOTH spouses, so the pair is
  reconciled by arrival order), a wife whose ``wife:`` row carries a married
  rather than maiden surname (the pair's surname matches neither spouse, so
  the edge is withheld and the persons are kept), and a third pair inside one
  couple (already filled, so it is withheld). Each class is attributed to the
  mechanism that decided it; nothing is merged on a guess.

- **same-name split rejoin** (section 18): the conservative classes a repeat
  mention can fall into -- two or more positively agreeing split variants
  (ambiguous: mint a new identity), no agreeing variant (mint a new identity),
  a no-conflict fact that names no existing suffix key (default identity), and
  a data-less variant (never a rejoin target). A golden floor of
  exact-suffix-positive cases is measured with the M060/S03 route on and off;
  a correct rejoin the route supplies must never be lost.

The script is OFFLINE and NETWORK-FREE: it runs the real extraction and the
real ``PersonGraph`` identity resolver over synthetic documents/graphs, never
the crawl transport, a cache, or a socket. Every printed row is a class name,
a count, or a disposition word -- no person name, place, id or document text
(INV-05). The census is over designed synthetic cases, not a real export: the
class attribution is the deliverable, and the operator's real-corpus counts
remain the documented owed step.

Usage:
  python scripts/measure_identity_ambiguity_census.py
  python scripts/measure_identity_ambiguity_census.py --section split-rejoin
  python scripts/measure_identity_ambiguity_census.py --json
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool.extraction import extract_relatives
from odessa_tool.graph import PersonGraph
from odessa_tool.normalization import load_variant_table

_URL = "https://example.invalid/identity-ambiguity-census.txt"

# ----------------------------------------------------------------------
# Grandparent reconciliation classes (docs/open_tasks.md section 17)
# ----------------------------------------------------------------------

# Class 1: a same-surname couple. The father/mother row surname matches both
# spouses, so the pair falls to the arrival-order tiebreak.
_SAME_SURNAME_SHEET = (
    "husband:  Quellenfeld  Jakob    1880 Friedenstal\n"
    "wife:     Quellenfeld  Anna     1884 Arzis\n"
    "children: Quellenfeld  Karl     1905\n"
    "father:   Quellenfeld  Peter    1850 Friedenstal\n"
    "mother:   Quellenfeld  Maria    1855 Arzis\n"
)

# Class 2: the wife's row carries a MARRIED surname (Braun), so her parents'
# surname matches neither stated surname -- the pair is withheld.
_MARRIED_SURNAME_SHEET = (
    "husband:  Mueller      Johann   1880 Friedenstal\n"
    "wife:     Braun        Anna     1884 Arzis\n"
    "children: Mueller      Karl     1905\n"
    "father:   Quellenfeld  Peter    1850 Tarutino\n"
    "mother:   Ahornbeck    Maria    1855 Tarutino\n"
)

# Class 3: a third father/mother pair inside one couple. The first two pairs
# fill the husband's and wife's sides; the third is withheld.
_THIRD_PAIR_SHEET = (
    "husband:  Mueller      Johann   1880 Friedenstal\n"
    "wife:     Braun        Anna     1884 Arzis\n"
    "children: Mueller      Karl     1905\n"
    "father:   Mueller      Peter    1850 Friedenstal\n"
    "mother:   Weber        Maria    1855 Arzis\n"
    "father:   Braun        Gustav   1852 Arzis\n"
    "mother:   Kessler      Eva      1856 Arzis\n"
    "father:   Quellenfeld  Emil     1854 Tarutino\n"
    "mother:   Ahornbeck    Berta    1858 Tarutino\n"
)


class _LogCapture(logging.Handler):
    def __init__(self) -> None:
        super().__init__()
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.messages.append(record.getMessage())


def _grandparent_observation(
    subject: tuple[str, str],
    text: str,
    husband_full_name: str,
    wife_full_name: str,
) -> dict[str, Any]:
    """Run the real extraction over one designed sheet and observe how its
    grandparent pair(s) were disposed of.

    The decisive signal is not merely "a fact exists": the census records
    which side of the subject's couple the grandparent pair attached to, so
    the arrival-order tiebreak can be told apart from a surname match. A
    pair is two facts (the father row and the mother row); a ``family_sheet``
    origin fact is the subject couple as parents, not a grandparent, so those
    are excluded from the grandparent counts.
    """
    logger = logging.getLogger("odessa_tool.extraction")
    previous_level = logger.level
    capture = _LogCapture()
    logger.addHandler(capture)
    logger.setLevel(logging.DEBUG)
    try:
        result = extract_relatives(text, subject[0], subject[1], _URL)
    finally:
        logger.removeHandler(capture)
        logger.setLevel(previous_level)

    grandparent_facts = [
        fact for fact in result.parent_child_facts
        if getattr(fact, "parent_cell_origin", None) == "grandparent"
    ]
    return {
        "parent_child_facts": len(result.parent_child_facts),
        "grandparent_facts": len(grandparent_facts),
        "husband_side_facts": sum(
            1 for fact in grandparent_facts
            if fact.child_name == husband_full_name
        ),
        "wife_side_facts": sum(
            1 for fact in grandparent_facts
            if fact.child_name == wife_full_name
        ),
        "unreconcilable_logged": sum(
            1 for message in capture.messages
            if "unreconcilable-grandparent-pair" in message
        ),
    }


def measure_grandparent_classes() -> dict[str, Any]:
    """Measure the three designed grandparent-reconciliation classes.

    The disposition words are the named mechanisms: ``tiebreak_husband_side``
    (the pair was reconciled by arrival order because the surname matched
    both spouses, so it lands on the husband), ``withheld_married_surname``
    (the pair matched neither spouse and the edge was withheld), and
    ``withheld_third_pair`` (the couple's sides were already filled). Every
    cluster is attributed exactly once, and a count is derived from the
    observed facts/log lines rather than assumed.
    """
    cases = (
        (
            "same_surname_couple", _SAME_SURNAME_SHEET,
            ("Jakob", "Quellenfeld"),
            "Jakob Quellenfeld", "Anna Quellenfeld",
        ),
        (
            "married_not_maiden_wife", _MARRIED_SURNAME_SHEET,
            ("Johann", "Mueller"),
            "Johann Mueller", "Anna Braun",
        ),
        (
            "third_pair", _THIRD_PAIR_SHEET,
            ("Johann", "Mueller"),
            "Johann Mueller", "Anna Braun",
        ),
    )
    rows: dict[str, Any] = {}
    for class_name, text, subject, husband, wife in cases:
        observation = _grandparent_observation(subject, text, husband, wife)
        if class_name == "same_surname_couple":
            # The tiebreak is proved by WHERE the pair landed: two facts
            # (father+mother) on the husband's side and none on the wife's.
            # A wife-side fact would mean the surname decided it, not arrival
            # order. ``count`` is the number of reconciled pairs observed.
            tiebreak_held = (
                observation["grandparent_facts"] == 2
                and observation["husband_side_facts"] == 2
                and observation["wife_side_facts"] == 0
            )
            disposition = (
                "tiebreak_husband_side" if tiebreak_held else "unexpected_tiebreak"
            )
            count = observation["grandparent_facts"] // 2
        elif class_name == "married_not_maiden_wife":
            # The pair matched neither stated surname: no grandparent fact at
            # all, and exactly one withheld-pair INFO line.
            withheld = (
                observation["grandparent_facts"] == 0
                and observation["unreconcilable_logged"] == 1
            )
            disposition = (
                "withheld_married_surname" if withheld else "unexpected_edge"
            )
            count = observation["unreconcilable_logged"]
        else:
            # The first two pairs (2 facts each) reconcile to the husband and
            # the wife; the third contributes nothing and is logged once.
            third_withheld = (
                observation["grandparent_facts"] == 4
                and observation["husband_side_facts"] == 2
                and observation["wife_side_facts"] == 2
                and observation["unreconcilable_logged"] == 1
            )
            disposition = (
                "withheld_third_pair" if third_withheld else "unexpected_edge"
            )
            count = observation["unreconcilable_logged"]
        rows[class_name] = {
            "count": count,
            "disposition": disposition,
            "parent_child_facts": observation["parent_child_facts"],
            "grandparent_facts": observation["grandparent_facts"],
            "husband_side_facts": observation["husband_side_facts"],
            "wife_side_facts": observation["wife_side_facts"],
            "withheld_log_lines": observation["unreconcilable_logged"],
        }
    return {
        "clusters": len(rows),
        "attributed": sum(
            1 for row in rows.values() if not row["disposition"].startswith("unexpected")
        ),
        "classes": rows,
    }


# ----------------------------------------------------------------------
# Same-name split-rejoin classes (docs/open_tasks.md section 18)
# ----------------------------------------------------------------------

_GIVEN = "Anna"
_SURNAME = "Weber"
_PLACE = "Arzis"


def _graph_with_default(year: str) -> PersonGraph:
    graph = PersonGraph()
    table = load_variant_table()
    default = graph.get_or_create_person(_GIVEN, _SURNAME, table, 0)
    graph.merge_person_attrs(default.id, birth_year=year, birth_place=_PLACE)
    return graph


def _add_variant(
    graph: PersonGraph, suffix: str, birth_year: str | None,
) -> None:
    table = load_variant_table()
    person = graph.get_or_create_person(
        _GIVEN, _SURNAME, table, 1, identity_suffix=suffix,
    )
    if birth_year is not None:
        graph.merge_person_attrs(person.id, birth_year=birth_year)


def _case_disposition(suffix: str | None, expected_suffix: str | None) -> str:
    if suffix is None:
        return "default"
    if expected_suffix is not None and suffix == expected_suffix:
        return "correct_rejoin"
    return "new_identity"


def measure_split_rejoin_classes() -> dict[str, Any]:
    """Measure the four conservative split-rejoin classes plus the exact-
    suffix golden floor, before and after the M060/S03 route."""
    table = load_variant_table()

    def resolve(graph: PersonGraph, birth_year: str, place: str | None = None):
        return graph.resolve_identity_suffix(
            _GIVEN, _SURNAME, table, birth_year, place,
        )

    def case_multiple_agreeing():
        graph = _graph_with_default("1880")
        _add_variant(graph, "1914", "1914")
        _add_variant(graph, "parent-pair-a", "1914")
        return resolve(graph, "1914"), None

    def case_no_agreeing_variant():
        graph = _graph_with_default("1880")
        _add_variant(graph, "1940", "1940")
        return resolve(graph, "1914"), None

    def case_no_key_residual():
        graph = _graph_with_default("1910")
        return resolve(graph, "1914", _PLACE), None

    def case_data_less_variant():
        graph = _graph_with_default("1880")
        _add_variant(graph, "statement-a", None)
        return resolve(graph, "1914"), None

    def case_exact_suffix_golden(exact_route: bool):
        graph = _graph_with_default("1910")
        graph.exact_suffix_identity_route = exact_route
        _add_variant(graph, "1914", "1914")
        return resolve(graph, "1914"), "1914"

    cases = {
        "multiple_agreeing_variants": case_multiple_agreeing,
        "no_agreeing_variant": case_no_agreeing_variant,
        "no_key_residual": case_no_key_residual,
        "data_less_variant": case_data_less_variant,
    }
    classes: dict[str, Any] = {}
    for name, case in cases.items():
        suffix, expected = case()
        disposition = _case_disposition(suffix, expected)
        classes[name] = {
            "count": 1,
            "before": disposition,
            "after": disposition,
        }

    # The golden floor: a correct exact-suffix rejoin the M060 route supplies.
    before_suffix, expected = case_exact_suffix_golden(False)
    after_suffix, _ = case_exact_suffix_golden(True)
    classes["exact_suffix_golden"] = {
        "count": 1,
        "before": _case_disposition(before_suffix, expected),
        "after": _case_disposition(after_suffix, expected),
    }
    correct_lost_before = 0 if classes["exact_suffix_golden"]["before"] == "correct_rejoin" else 1
    correct_lost_after = 0 if classes["exact_suffix_golden"]["after"] == "correct_rejoin" else 1
    return {
        "classes": classes,
        "clusters": len(classes),
        "correct_lost_before": correct_lost_before,
        "correct_lost_after": correct_lost_after,
    }


# ----------------------------------------------------------------------
# Output
# ----------------------------------------------------------------------


def _render_text(result: dict[str, Any]) -> str:
    lines: list[str] = []
    grandparent = result.get("grandparent")
    if grandparent is not None:
        lines.append("grandparent_reconciliation:")
        for name, row in grandparent["classes"].items():
            lines.append(
                f"  {name} count={row['count']} disposition={row['disposition']}"
                f" grandparent_facts={row['grandparent_facts']}"
                f" husband_side={row['husband_side_facts']}"
                f" wife_side={row['wife_side_facts']}"
                f" withheld_log_lines={row['withheld_log_lines']}"
            )
        lines.append(
            f"  clusters={grandparent['clusters']} attributed={grandparent['attributed']}"
        )
    split = result.get("split_rejoin")
    if split is not None:
        if lines:
            lines.append("")
        lines.append("split_rejoin:")
        lines.append("  class                         before         after")
        for name, row in split["classes"].items():
            lines.append(
                f"  {name:<29} {row['before']:<14} {row['after']}"
            )
        lines.append(
            f"  correct_lost before={split['correct_lost_before']} "
            f"after={split['correct_lost_after']}"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Name-free census of the INV-02 conservative identity residuals",
    )
    parser.add_argument(
        "--section", choices=("grandparent", "split-rejoin", "all"), default="all",
    )
    parser.add_argument("--json", action="store_true", help="emit the census as JSON")
    args = parser.parse_args(argv)

    result: dict[str, Any] = {}
    if args.section in ("grandparent", "all"):
        result["grandparent"] = measure_grandparent_classes()
    if args.section in ("split-rejoin", "all"):
        result["split_rejoin"] = measure_split_rejoin_classes()

    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(_render_text(result))
    # A designed case whose observed disposition contradicts its class is a
    # loud failure, never a plausible-looking count.
    grandparent = result.get("grandparent")
    if grandparent is not None and grandparent["attributed"] != grandparent["clusters"]:
        return 1
    split = result.get("split_rejoin")
    if split is not None and split["correct_lost_after"] != 0:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
