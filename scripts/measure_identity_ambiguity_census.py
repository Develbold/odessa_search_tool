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
  a data-less variant (never a rejoin target). Each class is measured as a
  COUNT of designed cases, before and after the M060/S03 exact-suffix route,
  against a declared ground truth: the conservative classes must land on the
  same person with the route on as with it off, and the golden floor of
  exact-suffix-positive cases must move from the default identity to the
  split-off variant the route supplies -- a correct rejoin the route supplies
  is never lost (``correct_lost == 0`` after, the one number the CLI fails on).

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
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool.extraction import extract_relatives
from odessa_tool.graph import PersonGraph, _fact_positively_agrees_with_variant
from odessa_tool.normalization import (
    load_variant_table,
    normalize_display_casing,
    person_identity_key,
)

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

# The one class whose whole point is that the M060/S03 route CHANGES the
# answer: a correct rejoin the pre-route engine dropped. Every other class
# must resolve identically with the route on and off (``perturbed`` below is
# empty), which is what "the route does not touch the conservative classes"
# means as a measurement rather than a claim.
_ROUTE_SENSITIVE_CLASSES = frozenset({"exact_suffix_golden"})


def _identity_key():
    """The canonical (given, surname) key every designed case lives under --
    the same ``person_identity_key`` vocabulary the graph indexes with, so the
    census never invents a second name comparison (INV-02)."""
    return person_identity_key(
        normalize_display_casing(_GIVEN), normalize_display_casing(_SURNAME),
        load_variant_table(),
    )


def _indexed_person(graph: PersonGraph, suffix: str | None) -> str | None:
    """The person id the fact's resolved suffix routes to.

    ``None`` means the suffix names no identity already in the index, so
    ``get_or_create_person`` would mint a NEW node for it: exactly the
    conservative duplicate INV-02 prefers over a guess. A ``None`` suffix is
    the default identity's own key, so this one lookup answers "who would
    receive this fact?" for all three answers the resolver can give."""
    key = _identity_key()
    return graph.identity_index_snapshot().get((key.given, key.surname, suffix))


def _graph_with_default(
    year: str, place: str | None = _PLACE,
) -> tuple[PersonGraph, str]:
    graph = PersonGraph()
    table = load_variant_table()
    default = graph.get_or_create_person(_GIVEN, _SURNAME, table, 0)
    graph.merge_person_attrs(default.id, birth_year=year, birth_place=place)
    return graph, default.id


def _add_variant(
    graph: PersonGraph,
    suffix: str,
    birth_year: str | None = None,
    birth_place: str | None = None,
) -> str:
    table = load_variant_table()
    person = graph.get_or_create_person(
        _GIVEN, _SURNAME, table, 1, identity_suffix=suffix,
    )
    if birth_year is not None:
        graph.merge_person_attrs(person.id, birth_year=birth_year)
    if birth_place is not None:
        graph.merge_person_attrs(person.id, birth_place=birth_place)
    return person.id


@dataclass(frozen=True)
class _SplitRejoinCase:
    """One designed fact-against-population shape.

    ``build`` returns ``(graph, expected)`` where ``expected`` is the person
    id the repeat fact must resolve to -- the default identity, or a
    split-off variant -- or ``None`` when the conservative answer is a NEW
    identity (a duplicate a human merges in Gramps). ``birth_year`` /
    ``birth_place`` are what the repeat fact states; the graph is built fresh
    per measurement and per route setting so the two runs cannot see each
    other's nodes.
    """

    build: Callable[[], tuple[PersonGraph, str | None]]
    birth_year: str | None
    birth_place: str | None


def _case_multiple_agreeing_pair_and_year() -> tuple[PersonGraph, str | None]:
    graph, _ = _graph_with_default("1880")
    # Two split-off identities under non-year keys (a register parent pair
    # and a statement key) that BOTH state the repeat's exact birth year:
    # two positive agreements, so the engine may not pick one.
    _add_variant(graph, "parent-pair-a", birth_year="1914")
    _add_variant(graph, "statement-b", birth_year="1914")
    return graph, None


def _case_multiple_agreeing_year_and_place() -> tuple[PersonGraph, str | None]:
    graph, _ = _graph_with_default("1880")
    # The measured split-identity shape: one variant agrees on the stated
    # year, the other on the stated place. Two real people fit the fact.
    _add_variant(graph, "parent-pair-a", birth_year="1914")
    _add_variant(graph, "arzis", birth_place="Arzis")
    return graph, None


def _case_near_miss_within_tolerance() -> tuple[PersonGraph, str | None]:
    graph, _ = _graph_with_default("1880")
    # 1914 conflicts with the 1880 default, and the 1910 variant is inside
    # the year tolerance but not EQUAL (and states no place): tolerance
    # alone is never a rejoin, so this stays a new identity.
    _add_variant(graph, "1910", birth_year="1910")
    return graph, None


def _case_variant_states_other_data() -> tuple[PersonGraph, str | None]:
    graph, _ = _graph_with_default("1880")
    # The variant recorded only a birth place, the fact states only a year:
    # no pair is stated on both sides, so nothing can agree.
    _add_variant(graph, "arzis", birth_place="Arzis")
    return graph, None


def _case_no_key_residual_with_variant() -> tuple[PersonGraph, str | None]:
    graph, default_id = _graph_with_default("1910")
    # 1912 is inside the default's tolerance (no conflict, so the variant
    # scan never runs) and names no existing suffix key: the crowded-cluster
    # residual -- the default receives the fact.
    _add_variant(graph, "1914", birth_year="1914")
    return graph, default_id


def _case_no_key_residual_without_variant() -> tuple[PersonGraph, str | None]:
    graph, default_id = _graph_with_default("1910")
    return graph, default_id


def _case_data_less_variant() -> tuple[PersonGraph, str | None]:
    graph, _ = _graph_with_default("1880")
    # A split-off identity whose birth data was never recorded cannot be a
    # rejoin target: positive agreement needs one stated pair.
    _add_variant(graph, "statement-a")
    return graph, None


def _case_two_data_less_variants() -> tuple[PersonGraph, str | None]:
    graph, _ = _graph_with_default("1880")
    _add_variant(graph, "statement-a")
    _add_variant(graph, "parent-pair-b")
    return graph, None


def _case_exact_suffix_year() -> tuple[PersonGraph, str | None]:
    graph, _ = _graph_with_default("1910")
    # The fact does NOT conflict with the default (4 years apart), so no
    # variant is consulted; only the exact-suffix route can find it. Its
    # own stated year is already an index key: positive, exact evidence.
    variant_id = _add_variant(graph, "1914", birth_year="1914")
    return graph, variant_id


def _case_exact_suffix_place() -> tuple[PersonGraph, str | None]:
    graph, _ = _graph_with_default("1910", place=None)
    # The same proof on the other suffix producer: the key is the normalized
    # PLACE the split identity is indexed under, not a year.
    variant_id = _add_variant(graph, "tarutino", birth_place="Tarutino")
    return graph, variant_id


# Every designed case, grouped by the mechanism it attributes. Each case's
# ``expected`` target is the ground truth its class names, so the count per
# class is a measurement of observed resolves, never a literal.
_SPLIT_REJOIN_CLASSES: dict[str, tuple[_SplitRejoinCase, ...]] = {
    "multiple_agreeing_variants": (
        _SplitRejoinCase(_case_multiple_agreeing_pair_and_year, "1914", None),
        _SplitRejoinCase(_case_multiple_agreeing_year_and_place, "1914", "Arzis"),
    ),
    "no_agreeing_variant": (
        _SplitRejoinCase(_case_near_miss_within_tolerance, "1914", None),
        _SplitRejoinCase(_case_variant_states_other_data, "1940", None),
    ),
    "no_key_residual": (
        _SplitRejoinCase(_case_no_key_residual_with_variant, "1912", None),
        _SplitRejoinCase(_case_no_key_residual_without_variant, "1912", None),
    ),
    "data_less_variant": (
        _SplitRejoinCase(_case_data_less_variant, "1914", None),
        _SplitRejoinCase(_case_two_data_less_variants, "1914", None),
    ),
    "exact_suffix_golden": (
        _SplitRejoinCase(_case_exact_suffix_year, "1914", None),
        _SplitRejoinCase(_case_exact_suffix_place, None, "Tarutino"),
    ),
}


def _disposition(
    suffix: str | None, target: str | None, expected: str | None,
    default_id: str | None,
) -> str:
    """Name what happened to the fact, in the census vocabulary:
    ``new_identity`` (a node that does not exist yet would be minted, the
    conservative duplicate), ``default`` (the unsuffixed default identity
    receives it), ``correct_rejoin`` (it lands on the split-off variant the
    case designed as the right target) or ``wrong_rejoin`` (it lands on some
    other existing person -- an over-merge, the one outcome INV-02 forbids)."""
    if target is None:
        return "new_identity"
    if suffix is None:
        return "default"
    if expected is not None and target == expected:
        return "correct_rejoin"
    return "wrong_rejoin"


def _observe_split_rejoin_case(
    case: _SplitRejoinCase, *, exact_route: bool,
) -> dict[str, Any]:
    """Resolve one designed case with the M060/S03 route off (``before``) or
    on (``after``) and report which person would receive the fact.

    The agreeing-variant count is the class PRE-CONDITION, computed with the
    engine's own predicate (``_fact_positively_agrees_with_variant`` -- no
    second comparison is written here, INV-02): it proves, for example, that
    the multiple-agreement class really had two candidates when the engine
    refused to choose.
    """
    graph, expected = case.build()
    graph.exact_suffix_identity_route = exact_route
    table = load_variant_table()
    default_id = _indexed_person(graph, None)
    agreeing = sum(
        1
        for variant in graph.identity_variants(_GIVEN, _SURNAME, table)
        if _fact_positively_agrees_with_variant(
            variant, case.birth_year, case.birth_place,
        )
    )
    suffix = graph.resolve_identity_suffix(
        _GIVEN, _SURNAME, table, case.birth_year, case.birth_place,
    )
    target = _indexed_person(graph, suffix)
    return {
        "disposition": _disposition(suffix, target, expected, default_id),
        # The correctness bit: did the fact reach the person the case says
        # it belongs to (or a new node where the conservative answer is
        # "nobody existing")? A golden-floor rejoin that falls back to the
        # default is a LOST correct rejoin, which is what the CLI fails on.
        "correct_lost": target != expected,
        "agreeing_variants": agreeing,
    }


def measure_split_rejoin_classes() -> dict[str, Any]:
    """Measure the four conservative split-rejoin classes plus the exact-
    suffix golden floor, before and after the M060/S03 route.

    Each class reports how many designed cases it contains and how many of
    them resolved each way, before and after the route. The attribution the
    slice asks for is the pair of those counts: the conservative classes
    keep their answer (``perturbed`` stays empty), while the golden floor
    moves ``default -> correct_rejoin`` and ``correct_lost`` drops to 0.
    """
    classes: dict[str, Any] = {}
    for name, cases in _SPLIT_REJOIN_CLASSES.items():
        row: dict[str, Any] = {
            "count": len(cases),
            "agreeing_variants": 0,
            "before_count": {},
            "after_count": {},
            "correct_lost_before": 0,
            "correct_lost_after": 0,
        }
        for case in cases:
            for phase, exact_route in (("before", False), ("after", True)):
                observation = _observe_split_rejoin_case(
                    case, exact_route=exact_route,
                )
                counts = row[f"{phase}_count"]
                disposition = observation["disposition"]
                counts[disposition] = counts.get(disposition, 0) + 1
                if observation["correct_lost"]:
                    row[f"correct_lost_{phase}"] += 1
                if phase == "before":
                    row["agreeing_variants"] += observation["agreeing_variants"]
        for phase in ("before", "after"):
            counts = row[f"{phase}_count"]
            # One disposition per class is the attribution; a class whose
            # cases split across answers is reported as ``mixed`` and fails
            # the census rather than being summarized into a plausible word.
            row[phase] = next(iter(counts)) if len(counts) == 1 else "mixed"
        classes[name] = row

    perturbed = [
        name for name, row in classes.items()
        if name not in _ROUTE_SENSITIVE_CLASSES and row["before"] != row["after"]
    ]
    attributed = sum(
        1 for name, row in classes.items()
        if "mixed" not in (row["before"], row["after"])
        and row["correct_lost_after"] == 0
        and name not in perturbed
    )
    return {
        "classes": classes,
        "clusters": len(classes),
        "attributed": attributed,
        "perturbed": perturbed,
        "correct_lost_before": sum(
            row["correct_lost_before"] for row in classes.values()
        ),
        "correct_lost_after": sum(
            row["correct_lost_after"] for row in classes.values()
        ),
    }


# ----------------------------------------------------------------------
# Output
# ----------------------------------------------------------------------


def _tally(row: dict[str, Any], phase: str) -> str:
    """One class' before/after answer with its case count, e.g.
    ``new_identity(2)``. A ``mixed`` class prints its raw tally
    (``default=1+new_identity=1``) so the contradictory observation is
    visible instead of being hidden behind one plausible word."""
    counts = row[f"{phase}_count"]
    word = row[phase]
    if word != "mixed":
        return f"{word}({counts.get(word, 0)})"
    return "+".join(f"{key}={value}" for key, value in sorted(counts.items()))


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
        lines.append(
            "  class                         cases before(count)"
            "       after(count)        correct_lost(before/after)"
        )
        for name, row in split["classes"].items():
            lines.append(
                f"  {name:<29} {row['count']:<5}"
                f" {_tally(row, 'before'):<19}"
                f" {_tally(row, 'after'):<23}"
                f" {row['correct_lost_before']}/{row['correct_lost_after']}"
            )
        lines.append(
            f"  clusters={split['clusters']} attributed={split['attributed']}"
            f" perturbed={len(split['perturbed'])}"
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
    if split is not None:
        # The golden floor's whole contract: no correct rejoin the route
        # supplies may be lost, no conservative class may be perturbed, and
        # no class may split across two answers.
        if split["correct_lost_after"] != 0:
            return 1
        if split["attributed"] != split["clusters"]:
            return 1
        if split["perturbed"]:
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
