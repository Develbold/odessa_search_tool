"""The name-free measured record of war-death contexts (M045/S03 T03).

The milestone's promise is a measured record that shows how many of the
war dead the engine now surfaces.  S01 logs one INFO line per surfaced
reading and S02 teaches the replay harness to classify the fact; this
module is the counting surface that supersedes neither but outlives
both: it reads an exported review index and tallies the
``death_context`` facts it already carries.

Why a separate read-only command rather than a log line: the count must
be derivable from the review export -- the durable artifact a reviewer
and a later measurement both read -- and it must be name-free by
construction.  The output carries only counts and the three tokens the
canonical fact value already carries (the war name, the kind token, and
the stated year); no given/surname, no verbatim remark, no document
text ever enters the report (INV-05 review discipline, the same reason
the harness JSON is comment-free).

D153/MEM651 honesty: a stated year that contradicts the named war is
counted under whatever war S01 resolved -- the record is faithful to
the index facts, never "reconciled".  A missing remark states no year,
so its empty year is bucketed as ``no stated year`` rather than
inventing one.

The module is read-only: it loads the index through
``review_harness.load_review_export`` (the same loud validation the
explorer and harness use), reads the already-materialized index facts,
and writes nothing anywhere.  ``run`` prints one report to stdout.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import review_harness

REPORT_SCHEMA_VERSION = 1

# The bucket a fact with no stated year lands in.  A ``missing`` remark
# ("vermisst im 1. Weltkrieg") states a disappearance, not a year, so
# the canonical value carries an empty year; reporting it as a year
# would invent a date the document never gave.
NO_STATED_YEAR = "no stated year"

# The only facts this record counts, and the one field name the export
# and harness share for them (M045/S01-S03).
DEATH_CONTEXT_FIELD = "death_context"


def _increment(bucket: dict[str, int], key: str) -> None:
    bucket[key] = bucket.get(key, 0) + 1


def count_death_contexts(index_path: Path | str) -> dict:
    """Count the review index's war-death facts, name-free.

    Reads the export via :func:`review_harness.load_review_export` (a
    missing, unreadable, corrupt or future-schema index raises exactly
    as it does for the harness) and tallies every person's
    ``death_context`` fact.  The canonical value is
    ``"<war>|<kind>|<year or empty>"``
    (``DeathContext.display_value()``): split on the first two
    separators, never on a year that might itself contain one.

    Returns a plain, JSON-serializable dict:

    ``total_persons``
        every person entry the index lists.
    ``war_dead_persons``
        persons carrying at least one ``death_context`` fact (one fact
        per person by construction).
    ``death_context_facts``
        the fact count itself (equal to the person count while a person
        carries one context; kept explicit so a future second reading
        cannot silently change the meaning of the person total).
    ``by_war`` / ``by_kind`` / ``by_stated_year``
        per-token subtotals; an empty year lands in the literal
        ``no stated year`` bucket.

    Every value is an int or a token string drawn from the canonical
    fact value -- never a given/surname and never an ``evidence_text``
    remark.  A fact value that does not carry two separators is store
    drift the export can never produce; it raises ``ValueError`` naming
    the fact rather than being counted under a guessed war.
    """
    export = review_harness.load_review_export(index_path)
    people = export.index["people"]

    by_war: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    by_year: dict[str, int] = {}
    war_dead_persons = 0
    death_context_facts = 0

    for person in people:
        carries_context = False
        for fact in person.get("facts") or []:
            if not isinstance(fact, dict) or fact.get("field") != DEATH_CONTEXT_FIELD:
                continue
            value = fact.get("value")
            if not isinstance(value, str):
                raise ValueError(
                    f"{export.index_path}: death_context fact "
                    f"{fact.get('fact_id')!r} has a non-string value"
                )
            parts = value.split("|", 2)
            if len(parts) != 3:
                raise ValueError(
                    f"{export.index_path}: death_context fact "
                    f"{fact.get('fact_id')!r} has a value without the canonical "
                    f"'war|kind|year' shape: {value!r}"
                )
            war, kind, year = parts
            _increment(by_war, war)
            _increment(by_kind, kind)
            _increment(by_year, year or NO_STATED_YEAR)
            death_context_facts += 1
            carries_context = True
        if carries_context:
            war_dead_persons += 1

    return {
        "total_persons": len(people),
        "war_dead_persons": war_dead_persons,
        "death_context_facts": death_context_facts,
        "by_war": dict(sorted(by_war.items())),
        "by_kind": dict(sorted(by_kind.items())),
        "by_stated_year": dict(sorted(by_year.items())),
    }


def _format_bucket(bucket: dict[str, int]) -> str:
    return ", ".join(f"{key}: {count}" for key, count in bucket.items()) or "none"


def format_report(counts: dict) -> str:
    """The human, name-free report: one totals line plus the three
    subtotal lines.  The only strings are the war name, the kind token
    and the stated year (or the literal ``no stated year``)."""
    return "\n".join([
        f"review death-context: {counts['total_persons']} person(s) in the index, "
        f"{counts['war_dead_persons']} war-dead "
        f"({counts['death_context_facts']} death_context fact(s))",
        f"  by war: {_format_bucket(counts['by_war'])}",
        f"  by kind: {_format_bucket(counts['by_kind'])}",
        f"  by stated year: {_format_bucket(counts['by_stated_year'])}",
    ])


def format_json(counts: dict) -> str:
    """The machine form: the same name-free counts, schema-versioned and
    stable-keyed for scripted before/after measurement."""
    payload = {"schema_version": REPORT_SCHEMA_VERSION}
    payload.update(counts)
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)


def register(subparsers: argparse._SubParsersAction) -> None:
    """Add the ``review-death-context`` parser, the exact cache_cli /
    review-serve / review-harness pattern (``set_defaults(command=...)``,
    dispatched in ``cli.main`` before any crawl-argument validation)."""
    parser = subparsers.add_parser(
        "review-death-context",
        help="Count the war-death contexts a review export surfaces (name-free)",
        description="Read a review index and tally the death_context facts it carries: "
                    "total persons, war-dead persons, and per-war / per-kind / "
                    "per-stated-year subtotals. The report is name-free -- counts and "
                    "the canonical war/kind/year tokens only -- and the command never "
                    "fetches, never writes a file (--json for the machine-readable form)",
    )
    parser.set_defaults(command="review-death-context")
    parser.add_argument(
        "index", type=Path,
        help="Path to a <base>_review.json review index (its documents store is "
             "resolved as the sibling directory the index names)",
    )
    parser.add_argument(
        "--json", action="store_true",
        help="Print the schema_version-1 JSON counts instead of the human report",
    )


def run(args: argparse.Namespace) -> int:
    """Run ``review-death-context``: count and print one name-free report.

    A missing, unreadable, corrupt or future-schema index fails here with
    exit 2 naming the file (review-serve's convention); exit 0 on a
    completed count, an index with no war-death facts included.  Like the
    other review commands this path never needs --given/--surname/
    --contact, never creates odessa_results, never prompts about
    robots.txt, and never fetches; the module writes nothing anywhere.
    """
    try:
        counts = count_death_contexts(args.index)
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(format_json(counts) if args.json else format_report(counts))
    return 0
