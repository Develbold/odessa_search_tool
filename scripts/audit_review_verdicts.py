"""Read-only provenance audit of a review export's ``incorrect`` verdicts (M050/S01).

The reviewed corpus is the project's human ground truth, but a verdict
sidecar is append-only and keyed by the export's ``fact_id``, which embeds
the in-run ``P<n>`` handle and recycles when a re-crawl renumbers people
(D150).  A label recorded against an old id therefore has one of three
provenances: it is genuinely stale (nothing current matches), it was
re-anchored to a current fact through its cross-crawl identity
(``stable_fact_id`` / legacy ``stable_key``), or its id is still current.
Only the last two can be judged against today's extraction, and of those
only the non-warning facts are extraction errors worth chasing.  This
script separates those classes before a milestone tunes against labels
that no longer mean what the reviewer meant.

Read-only by construction: it opens the review index and the sidecar for
reading only, never calls a write API, and never mutates the index, the
sidecar, the graph or any export (the annotation-only boundary MEM046
honours).  ``tests/test_review_verdict_audit.py`` pins that both inputs
keep their bytes.

Classification
--------------

Every *latest* sidecar record (last line wins per ``fact_id``, the store's
documented rule) whose verdict is ``incorrect`` is resolved against the
current index in this order -- a tier resolves only when it names exactly
one current fact, so an ambiguous identity never guesses (it falls through
and is reported):

1. the record's ``stable_fact_id`` (D151 cross-crawl identity);
2. the record's legacy ``stable_key`` (name + field + value);
3. the record's ``fact_id`` when that id still exists in this export.

The resolution yields an *anchor* class:

- ``unmatched_old_fact`` -- nothing matches and the record's id is gone;
- ``reanchored_fact`` -- a stable identity matches but the record's own
  ``fact_id`` is no longer the fact it names (or is gone);
- ``current_fact`` -- the record's ``fact_id`` is still that fact.

The resolved fact's kind is recorded independently (``warning`` /
``person`` / ``relationship`` / ``marriage``), because a warning label is
symptom noise rather than an extraction error.  The row's single ``class``
label uses this documented precedence so the classes sum to the total:

1. ``unmatched_old_fact`` (nothing to act on);
2. ``warning`` (a current warning-only label);
3. ``reanchored_fact`` (stale id, stable identity still live);
4. ``person`` / ``relationship`` / ``marriage`` (label still on its own
   current id -- the actionable extraction-error classes);
5. ``current_fact`` (a current fact whose kind this auditor does not know:
   a forward-compatible fallback, never a silent drop).

The report keeps the anchor and kind cross-tabs as well, so the actionable
remainder by kind is readable without re-deriving it.

INV-05 (no real personal data in tracked files)
-----------------------------------------------

The default report is name-free in both text and ``--json`` mode: no
person names, document text, evidence snippets, values, URLs, paths or
comment bodies are emitted.  A row carries the old/current ``fact_id``
(operator ids, not names), the class fields, a structural summary such as
``person:birth_year`` / ``relationship:parent``, and a comment presence +
length only.  ``--include-comments`` opts into printing the raw reviewer
comments for an operator debugging run; stdout is never committed, and the
live JSON/sidecar stay untracked operator state.

Exit codes: 0 success (including an absent sidecar -- a fresh export has no
verdicts); 2 the review index is missing, unreadable or unsupported.

Usage:
  python scripts/audit_review_verdicts.py \
      [--review odessa_results/MusterWoltdamm_Lydia_review.json] \
      [--verdicts <sibling>_review_verdicts.jsonl] \
      [--json] [--include-comments]
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

# Ensure the worktree source is found before an editable install that may
# point at another checkout (same preamble as the sibling scripts).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool.review_explorer import ReviewSession, _fact_stable_key  # noqa: E402
from odessa_tool.review_verdicts import (  # noqa: E402
    VerdictStore,
    stable_fact_id_for_fact,
    store_path_for_index,
)

SUMMARY_PREFIX = "audit_review_verdicts:"
DEFAULT_REVIEW = Path("odessa_results/MusterWoltdamm_Lydia_review.json")

EXIT_OK = 0
EXIT_INPUT_ERROR = 2

#: The verdict whose provenance this audit classifies.
AUDITED_VERDICT = "incorrect"

#: Anchor classes (how a record binds to the current export).
ANCHOR_UNMATCHED = "unmatched_old_fact"
ANCHOR_REANCHORED = "reanchored_fact"
ANCHOR_CURRENT = "current_fact"

#: The resolution tiers, in precedence order.
MATCH_STABLE_FACT_ID = "stable_fact_id"
MATCH_STABLE_KEY = "stable_key"
MATCH_FACT_ID = "fact_id"

#: Fact kinds that are actionable extraction errors; ``warning`` is
#: symptom noise by design (its shape is checked once the candidate is
#: admitted, never tuned as an extraction fact).
ACTIONABLE_KINDS = ("person", "relationship", "marriage")
FACT_KINDS = ("warning",) + ACTIONABLE_KINDS


@dataclass(frozen=True)
class Resolution:
    """One record's binding to the current export.

    ``fact_id``/``info`` are ``None`` for an unmatched record.  ``anchor``
    is the anchor class; ``matched_by`` names the tier that resolved it
    (``None`` when nothing did) and ``ambiguous`` lists the tiers that
    matched more than one current fact (never guessed, reported instead).
    """

    fact_id: str | None
    info: dict | None
    anchor: str
    matched_by: str | None
    ambiguous: tuple[str, ...] = ()

    @property
    def kind(self) -> str | None:
        return (self.info or {}).get("kind")


def build_current_identity_maps(session: ReviewSession) -> tuple[
    dict[str, dict], dict[str, list[str]], dict[str, list[str]]
]:
    """Index the current export three ways.

    Returns ``(fact_map, stable_id_to_fids, stable_key_to_fids)`` where
    ``fact_map`` is the explorer's existing fact join (so the audit reads
    exactly the shape every review payload reads) and the two reverse
    maps name every current fact id per cross-crawl identity.  A fact with
    no computable identity is omitted: an empty key must never match an
    empty stored field.
    """
    fact_map = session.fact_map()
    stable_id_to_fids: dict[str, list[str]] = {}
    stable_key_to_fids: dict[str, list[str]] = {}
    for fact_id, info in fact_map.items():
        stable_id = stable_fact_id_for_fact(info)
        if stable_id:
            stable_id_to_fids.setdefault(stable_id, []).append(fact_id)
        stable_key = _fact_stable_key(info)
        if stable_key:
            stable_key_to_fids.setdefault(stable_key, []).append(fact_id)
    return fact_map, stable_id_to_fids, stable_key_to_fids


def resolve_record(
    record: dict,
    fact_map: dict[str, dict],
    stable_id_to_fids: dict[str, list[str]],
    stable_key_to_fids: dict[str, list[str]],
) -> Resolution:
    """Bind one sidecar record to a current fact (see the module contract).

    Tiers run stable_fact_id -> stable_key -> fact_id.  A tier with more
    than one candidate is recorded ``ambiguous`` and skipped rather than
    guessed (the same refusal the re-anchor migrations make); a tier with
    exactly one candidate resolves.  The anchor class then says whether the
    record's own ``fact_id`` still names the resolved fact.
    """
    record_fact_id = record.get("fact_id") or ""
    ambiguous: list[str] = []

    def _resolved(fact_id: str, matched_by: str) -> Resolution:
        anchor = (
            ANCHOR_CURRENT
            if record_fact_id and record_fact_id == fact_id
            else ANCHOR_REANCHORED
        )
        return Resolution(
            fact_id=fact_id,
            info=fact_map[fact_id],
            anchor=anchor,
            matched_by=matched_by,
            ambiguous=tuple(ambiguous),
        )

    stored_stable_id = record.get("stable_fact_id") or ""
    if stored_stable_id:
        candidates = stable_id_to_fids.get(stored_stable_id, [])
        if len(candidates) == 1:
            return _resolved(candidates[0], MATCH_STABLE_FACT_ID)
        if len(candidates) > 1:
            ambiguous.append(MATCH_STABLE_FACT_ID)

    stored_stable_key = record.get("stable_key") or ""
    if stored_stable_key:
        candidates = stable_key_to_fids.get(stored_stable_key, [])
        if len(candidates) == 1:
            return _resolved(candidates[0], MATCH_STABLE_KEY)
        if len(candidates) > 1:
            ambiguous.append(MATCH_STABLE_KEY)

    if record_fact_id and record_fact_id in fact_map:
        return _resolved(record_fact_id, MATCH_FACT_ID)

    return Resolution(
        fact_id=None,
        info=None,
        anchor=ANCHOR_UNMATCHED,
        matched_by=None,
        ambiguous=tuple(ambiguous),
    )


def primary_class(anchor: str, kind: str | None) -> str:
    """The row's single class label (documented precedence in the module
    contract, so the class counts partition the audited records)."""
    if anchor == ANCHOR_UNMATCHED:
        return ANCHOR_UNMATCHED
    if kind == "warning":
        return "warning"
    if anchor == ANCHOR_REANCHORED:
        return ANCHOR_REANCHORED
    if kind in ACTIONABLE_KINDS:
        return kind
    return ANCHOR_CURRENT


def fact_summary(info: dict | None) -> str:
    """A structural, name-free summary of the resolved fact.

    Person and marriage facts show their field, a relationship shows its
    edge type, a warning is just ``warning``.  Values, names and evidence
    are deliberately absent (INV-05); the kind is already a column.
    """
    if not info:
        return "-"
    kind = info.get("kind")
    entry = info.get("entry") or {}
    if kind == "person":
        return f"person:{entry.get('field') or '?'}"
    if kind == "warning":
        return "warning"
    if kind == "relationship":
        return f"relationship:{entry.get('type') or '?'}"
    if kind == "marriage":
        return f"marriage:{entry.get('field') or '?'}"
    return str(kind or "unknown")


def _comment_text(record: dict) -> str:
    comment = record.get("comment")
    return comment if isinstance(comment, str) else ""


def audit_row(
    record: dict,
    resolution: Resolution,
    *,
    include_comments: bool = False,
) -> dict:
    """One name-free report row for an audited record.

    ``class`` is the partition label, ``anchor``/``fact_kind`` are the
    cross-tabs, and the identity fields say exactly which tier resolved it.
    The comment is never included unless *include_comments* is set; its
    presence and length keep rows comparable without exposing text that may
    carry a real family name (INV-05).
    """
    comment = _comment_text(record)
    row = {
        "old_fact_id": record.get("fact_id") or "",
        "class": primary_class(resolution.anchor, resolution.kind),
        "anchor": resolution.anchor,
        "fact_kind": resolution.kind,
        "stable_fact_id_present": bool(record.get("stable_fact_id")),
        "stable_key_present": bool(record.get("stable_key")),
        "matched_by": resolution.matched_by,
        "ambiguous": list(resolution.ambiguous),
        "current_fact_id": resolution.fact_id,
        "current_fact_kind": resolution.kind,
        "fact_summary": fact_summary(resolution.info),
        "comment_present": bool(comment),
        "comment_length": len(comment),
    }
    if include_comments and comment:
        row["comment"] = comment
    return row


def load_incorrect_records(
    verdicts_path: Path,
) -> tuple[list[dict], dict[str, int]]:
    """The latest record per ``fact_id`` whose verdict is ``incorrect``.

    Uses :class:`VerdictStore` for the store's own last-line-wins parse, so
    the audit reads exactly what every review payload reads.  Returns the
    records in first-seen order plus counts of skipped/malformed input
    (content is never echoed -- a sidecar comment may carry real family
    data).
    """
    store = VerdictStore(verdicts_path)
    loaded = store.load()
    malformed = store.malformed_lines()
    records = [rec for rec in loaded.values() if rec.get("verdict") == AUDITED_VERDICT]
    stats = {
        "live_records": len(loaded),
        "audited_records": len(records),
        "malformed_sidecar_lines": malformed,
    }
    return records, stats


def build_report(
    review_path: Path | str,
    verdicts_path: Path | str | None = None,
    *,
    include_comments: bool = False,
) -> dict:
    """Read both inputs and return the audit report (writes nothing).

    ``review_path`` is loaded through :class:`ReviewSession` so the fact
    map, stable keys and person/relationship joins are the explorer's own.
    A missing sidecar is an empty audit, not an error: a fresh export has
    no verdicts yet.  A missing or unsupported review index raises loudly
    (the CLI turns it into exit 2).
    """
    review_path = Path(review_path)
    if verdicts_path is None:
        verdicts_path = store_path_for_index(review_path)
    verdicts_path = Path(verdicts_path)

    session = ReviewSession.load(review_path)
    fact_map, stable_id_to_fids, stable_key_to_fids = build_current_identity_maps(session)
    records, stats = load_incorrect_records(verdicts_path)

    rows = []
    for record in records:
        resolution = resolve_record(
            record, fact_map, stable_id_to_fids, stable_key_to_fids
        )
        rows.append(audit_row(record, resolution, include_comments=include_comments))

    classes = {
        ANCHOR_UNMATCHED: 0,
        ANCHOR_REANCHORED: 0,
        ANCHOR_CURRENT: 0,
        "warning": 0,
        "person": 0,
        "relationship": 0,
        "marriage": 0,
    }
    anchors = {
        ANCHOR_UNMATCHED: 0,
        ANCHOR_REANCHORED: 0,
        ANCHOR_CURRENT: 0,
    }
    kinds = {kind: 0 for kind in FACT_KINDS}
    kinds["none"] = 0  # unmatched: no current fact to carry a kind
    kinds["unknown"] = 0  # a resolved fact whose kind this auditor does not know
    for row in rows:
        classes[row["class"]] += 1
        anchors[row["anchor"]] += 1
        kind = row["fact_kind"]
        if kind is None:
            kinds["none"] += 1
        elif kind in FACT_KINDS:
            kinds[kind] += 1
        else:
            kinds["unknown"] += 1

    actionable_by_kind = {kind: kinds[kind] for kind in ACTIONABLE_KINDS}
    return {
        "name_free": not include_comments,
        "total_incorrect": len(rows),
        "classes": classes,
        "anchor": anchors,
        "fact_kind": kinds,
        "actionable_by_kind": actionable_by_kind,
        "actionable_total": sum(actionable_by_kind.values()),
        "stable_fact_id_present": sum(1 for row in rows if row["stable_fact_id_present"]),
        "stable_key_present": sum(1 for row in rows if row["stable_key_present"]),
        "input_stats": stats,
        "records": rows,
    }


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def _clip(text: str, width: int) -> str:
    """One-line, width-bounded cell (comments may hold newlines)."""
    flat = " ".join(str(text).split())
    if len(flat) <= width:
        return flat
    return flat[: max(width - 2, 0)] + ".."


def _comment_cell(row: dict, include_comments: bool) -> str:
    if not row["comment_present"]:
        return "-"
    if include_comments:
        return _clip(row.get("comment", ""), 60)
    return f"yes({row['comment_length']}c)"


def render_text(report: dict, *, include_comments: bool = False) -> str:
    """The human report: summary lines plus one compact row per record."""
    counts = report["classes"]
    anchors = report["anchor"]
    kinds = report["fact_kind"]
    actionable = report["actionable_by_kind"]
    lines = [
        f"{SUMMARY_PREFIX} total_incorrect={report['total_incorrect']} "
        f"unmatched_old_fact={counts[ANCHOR_UNMATCHED]} "
        f"reanchored_fact={counts[ANCHOR_REANCHORED]} "
        f"current_fact={counts[ANCHOR_CURRENT]} "
        f"warning={counts['warning']} "
        f"person={counts['person']} "
        f"relationship={counts['relationship']} "
        f"marriage={counts['marriage']}",
        f"{SUMMARY_PREFIX} anchor unmatched={anchors[ANCHOR_UNMATCHED]} "
        f"reanchored={anchors[ANCHOR_REANCHORED]} "
        f"current={anchors[ANCHOR_CURRENT]} "
        f"| kind warning={kinds['warning']} person={kinds['person']} "
        f"relationship={kinds['relationship']} marriage={kinds['marriage']} "
        f"none={kinds['none']} unknown={kinds['unknown']} "
        f"| actionable={report['actionable_total']} "
        f"(person={actionable['person']} relationship={actionable['relationship']} "
        f"marriage={actionable['marriage']}) "
        f"| stable_fact_id={report['stable_fact_id_present']} "
        f"stable_key={report['stable_key_present']} "
        f"| malformed_lines={report['input_stats']['malformed_sidecar_lines']}",
    ]
    if include_comments:
        lines.append(f"{SUMMARY_PREFIX} WARNING: raw reviewer comments included (not name-free)")
    if not report["records"]:
        lines.append(f"{SUMMARY_PREFIX} no incorrect verdict records")
        return "\n".join(lines)

    header = (
        f"{'old_fact_id':<44} {'class':<18} {'sid':<4} {'skey':<5} "
        f"{'matched_by':<15} {'current_fact_id':<36} {'kind':<13} "
        f"{'summary':<28} comment"
    )
    lines.append(header)
    lines.append("-" * len(header))
    for row in report["records"]:
        lines.append(
            f"{_clip(row['old_fact_id'], 44):<44} "
            f"{row['class']:<18} "
            f"{'yes' if row['stable_fact_id_present'] else 'no':<4} "
            f"{'yes' if row['stable_key_present'] else 'no':<5} "
            f"{(row['matched_by'] or '-'):<15} "
            f"{_clip(row['current_fact_id'] or '-', 36):<36} "
            f"{(row['current_fact_kind'] or '-'):<13} "
            f"{_clip(row['fact_summary'], 28):<28} "
            f"{_comment_cell(row, include_comments)}"
        )
    return "\n".join(lines)


def render_json(report: dict) -> str:
    """The same structure as the text report, machine-readable."""
    return json.dumps(report, indent=2, sort_keys=False)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Read-only provenance audit of a review export's incorrect verdicts "
            "(M050/S01). Never writes to either input."
        )
    )
    parser.add_argument(
        "--review",
        default=str(DEFAULT_REVIEW),
        help=f"review index JSON (default: {DEFAULT_REVIEW})",
    )
    parser.add_argument(
        "--verdicts",
        default=None,
        help="verdict sidecar JSONL (default: the review index's sibling _review_verdicts.jsonl)",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="emit the report structure as JSON",
    )
    parser.add_argument(
        "--include-comments",
        action="store_true",
        help=(
            "print raw reviewer comments (operator debugging only; the default "
            "report is name-free per INV-05)"
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run the audit and print the report; returns the process exit code."""
    args = _parse_args(argv)
    try:
        report = build_report(
            args.review,
            args.verdicts,
            include_comments=args.include_comments,
        )
    except (OSError, ValueError) as exc:
        print(f"{SUMMARY_PREFIX} cannot read review inputs: {exc}", file=sys.stderr)
        return EXIT_INPUT_ERROR

    if args.as_json:
        print(render_json(report))
    else:
        print(render_text(report, include_comments=args.include_comments))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
