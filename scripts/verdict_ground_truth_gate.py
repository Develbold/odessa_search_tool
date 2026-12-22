"""Verdict-ground-truth gate (M015/S01): make the reviewer's verdicts
enforceable against a cache-only replay of the current algorithm.

The reviewer's ``correct`` / ``incorrect`` / recall (``missing``) marks in
the base-scoped verdicts sidecar (D081) are the project's only
human-confirmed ground truth, and today nothing enforces that they keep
holding across re-runs.  This script closes that loop:

1. It drives ``scripts/reexport_cache_only.py`` to regenerate the full
   export from the already-warm on-disk cache into a tmp output dir with
   structurally zero live requests (the raising-sentinel session makes a
   live request impossible; the runner and this script then both assert
   zero non-``(cached)`` request lines from the run's own search log).
2. It loads the run's own base-scoped verdicts sidecar and the original
   review index read-only (``review_verdicts`` / ``review_harness``).
3. It compares the replayed export against the sidecar via
   ``review_harness``'s exact identity-key fact matching (INV-02: exact
   normalization + variant table, never fuzzy).
4. Floor gate (hard): every fact marked ``correct`` of person /
   relationship / marriage kind must be found in the replayed export --
   exact value for person vital facts, the same typed pair for
   relationship facts, the same pair + marriage year/place for marriage
   facts.  A correct-marked fact whose person is absent from the replayed
   export is a *stale* loss; a present person whose fact value no longer
   appears is a *fact* loss.  Any loss exits non-zero with name-free
   counts and a per-kind breakdown.
5. Current-iteration gate (soft): every live recall marked ``missing`` is
   checked -- person-kind present under exact identity key, fact-kind
   recovered or honestly recorded as open work.  It reports
   found / open-work / failed counts and never reds the gate (an
   unrecoverable fact-kind recall is known open work until S02 lands).
6. ``incorrect``-marked facts are reported as counts, never required;
   warning-kind verdicts are reported under their own semantics (MEM126),
   outside the fact floor.
7. A gate report JSON (gitignored, name-bearing) is written as standing
   per-iteration evidence, and name-free counts (correct-found,
   recalls-found, incorrect-reported) are printed for recording in
   docs/open_tasks.md.

INV-05: this script is name-free on stdout -- real names, the export base
name and the evidence detail live only in the gitignored report JSON and
the gitignored tmp output dir; the sidecar copy used to seed the replay
is written only into the (gitignored) tmp output dir.  No engine
behavior changes (INV-01/02/03/05, D081/D085/D090/D076 hold).

Usage:
  python scripts/verdict_ground_truth_gate.py \
      --index odessa_results/<base>_review.json \
      --given <G> --surname <S> --contact <contact> \
      --max-tree-search-depth 1 --max-generations 5 --max-requests 5000 \
      --output-dir <tmp-output-dir> --cache-dir .odessa_cache
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

# Ensure the worktree source is found before an editable install that may
# point at another checkout (same preamble as scripts/compare_search_order.py
# and scripts/reexport_cache_only.py).
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from odessa_tool.normalization import person_identity_key  # noqa: E402
from odessa_tool.review_harness import ReviewExport, load_review_export  # noqa: E402
from odessa_tool.review_verdicts import (  # noqa: E402
    RECALL_FACT_FIELDS,
    VerdictStore,
    # The same duck-typed accessor stable_key_for_fact reads its facts
    # through, so the ambiguity census classifies a fact exactly as the key
    # computation does rather than re-deriving the shape.
    _attr_or_key,
    stable_key_for_fact,
    store_path_for_index,
)

GATE_SCHEMA_VERSION = 1

# The person vital fields / marriage fields a fact-kind verdict carries --
# identical to review_export.py's own lists, restated here so this module
# can describe a loss without importing graph.py (the same mirror-pin
# pattern review_harness uses).  RECALL_FACT_FIELDS above is the recall
# vocabulary, kept in review_verdicts.
_PERSON_FACT_FIELDS = ("birth_year", "birth_place", "death_year", "death_place", "sex")
_MARRIAGE_FACT_FIELDS = ("marriage_year", "marriage_place")


def export_base_name(given: str, surname: str) -> str:
    """The canonical per-run stem, the exact derivation
    ``CrawlConfig.export_base_name`` uses (``f"{surname}_{given}"`` with
    spaces -> underscores).  Kept here so the gate's fresh-index and
    sidecar-seed paths cannot drift from the export the replay writes."""
    return f"{surname}_{given}".replace(" ", "_")


# ----------------------------------------------------------------------
# Present-fact index over a review export
# ----------------------------------------------------------------------


def _sorted_key_pair(key_a, key_b) -> tuple:
    """A deterministic unordered pair of identity keys: sorted by their
    (given, surname) strings (review_harness._sorted_key_pair restated --
    this module imports no private harness name)."""
    a, b = (key_a.given, key_a.surname), (key_b.given, key_b.surname)
    return (a, b) if a <= b else (b, a)


@dataclass
class ExportFacts:
    """What one review export carries, shaped for exact identity-key
    matching (the same shape review_harness.replay_derivations builds,
    but read from the export's OWN index rather than re-derived):"""

    person_keys: set  # set[PersonKey] -- every present identity key
    person_facts: set  # set[(PersonKey, field, value)]
    parent_child_pairs: set  # set[(PersonKey, PersonKey)] parent -> child
    symmetric_pairs: set  # set[(type, frozenset({PersonKey, PersonKey}))]
    marriage_facts: set  # set[(sorted pair, field, value)]
    marriage_pairs: set  # set[sorted pair]


def build_export_facts(export) -> ExportFacts:
    """Build the present-fact index from a loaded review export.

    ``export`` is a ``review_harness.ReviewExport`` (from
    ``load_review_export``); its ``person_keys`` (id -> PersonKey) and
    ``index`` (people/relationships/marriages) are the only state read.
    Parent-child edges follow graph.build_relationship's direction rule
    (person_a = parent, person_b = child); spouse/sibling pairs are
    unordered.  Marriage facts key on the sorted identity-key pair."""
    person_keys = set(export.person_keys.values())
    person_facts: set = set()
    for person in export.index["people"]:
        key = export.person_keys.get(person["id"])
        if key is None:
            continue
        for fact in person.get("facts") or []:
            field = fact.get("field")
            value = fact.get("value")
            if field and value:
                person_facts.add((key, field, value))
    parent_child_pairs: set = set()
    symmetric_pairs: set = set()
    for rel in export.index["relationships"]:
        key_a = export.person_keys.get(rel["person_a"])
        key_b = export.person_keys.get(rel["person_b"])
        if key_a is None or key_b is None:
            continue
        if rel["type"] == "parent-child":
            parent_child_pairs.add((key_a, key_b))
        else:
            symmetric_pairs.add((rel["type"], frozenset((key_a, key_b))))
    marriage_facts: set = set()
    marriage_pairs: set = set()
    for marriage in export.index["marriages"]:
        key_a = export.person_keys.get(marriage["person_a"])
        key_b = export.person_keys.get(marriage["person_b"])
        if key_a is None or key_b is None:
            continue
        pair = _sorted_key_pair(key_a, key_b)
        marriage_pairs.add(pair)
        for fact in marriage.get("facts") or []:
            field = fact.get("field")
            value = fact.get("value")
            if field and value:
                marriage_facts.add((pair, field, value))
    return ExportFacts(
        person_keys=person_keys,
        person_facts=person_facts,
        parent_child_pairs=parent_child_pairs,
        symmetric_pairs=symmetric_pairs,
        marriage_facts=marriage_facts,
        marriage_pairs=marriage_pairs,
    )


# ----------------------------------------------------------------------
# Evaluation
# ----------------------------------------------------------------------

REASON_PERSON_ABSENT = "person-absent"
REASON_FACT_MISSING = "fact-missing"
REASON_NOT_EVALUABLE = "not-evaluable"


@dataclass
class GateResult:
    """The gate's name-free outcome."""

    correct_total: int = 0
    correct_found: int = 0
    correct_lost: int = 0
    correct_not_evaluable: int = 0
    incorrect_reported: int = 0
    warnings_correct: int = 0
    warnings_incorrect: int = 0
    unknown_facts: int = 0
    recalls_total: int = 0
    recalls_found: int = 0
    recalls_open_work: int = 0
    recalls_failed: int = 0
    # Name-free loss records: {"fact_id", "kind", "reason"}.  Names and
    # values never enter these; they live only in the gitignored report.
    losses: list = field(default_factory=list)
    # Name-free incorrect-record records (M094 review item 1): the reviewed-
    # incorrect facts the export still reports, so a growth in
    # ``incorrect_reported`` is auditable -- {"fact_id", "kind", "field"},
    # never a name or value. Mirrors ``losses``; lives only in the gitignored
    # report.
    incorrects: list = field(default_factory=list)
    recall_details: list = field(default_factory=list)
    # Stable-key ambiguity (section 120): export facts that share one verdict
    # stable key, so the verdict resolved through that key names more than one
    # fact and which one wins is export-order dependent. Reported, never acted
    # on -- see ``census_stable_key_ambiguity``.
    ambiguous_keys: int = 0
    ambiguous_facts: int = 0
    # Name-free ambiguity records: {"kind", "field", "facts"}. Never a name, a
    # value or the key itself -- the key embeds the owners' display names.
    ambiguities: list = field(default_factory=list)

    @property
    def floor_green(self) -> bool:
        """The floor gate is green only when every correct-marked
        person/relationship/marriage fact is found.  A definite loss
        (person absent or fact missing) reds; a not-evaluable fact
        (partial name, D-08) is an honest gap, reported but never red."""
        return self.correct_lost == 0

    def as_counts(self) -> dict[str, int]:
        """The full name-free count dict, in the exact shape
        ``format_report_json`` writes under ``counts``.  This is the
        programmatic surface the real-corpus test and the golden baseline
        compare against: names, values, losses and recall detail never
        enter it (INV-05)."""
        return {
            "correct_total": self.correct_total,
            "correct_found": self.correct_found,
            "correct_lost": self.correct_lost,
            "correct_not_evaluable": self.correct_not_evaluable,
            "incorrect_reported": self.incorrect_reported,
            "warnings_correct": self.warnings_correct,
            "warnings_incorrect": self.warnings_incorrect,
            "unknown_facts": self.unknown_facts,
            "recalls_total": self.recalls_total,
            "recalls_found": self.recalls_found,
            "recalls_open_work": self.recalls_open_work,
            "recalls_failed": self.recalls_failed,
        }


def _loss_field_label(fact) -> str:
    """The name-free field label of one lost fact, for the tracked-corpus
    line's ``fields=`` breakdown.

    A person/marriage fact names its own field (``birth_year``,
    ``marriage_year``).  A relationship has no field, so its edge type is
    the label (``relationship/parent-child``) -- a shape name, never a
    person name or value."""
    if fact.kind == "relationship":
        return f"relationship/{fact.owner.get('type') or 'unknown'}"
    return str(fact.entry.get("field") or fact.kind)


def _fact_is_found(fact_export, fresh: ExportFacts, fact) -> tuple[bool, str | None]:
    """Whether a correct-marked fact is present in the replayed export.

    Returns ``(found, reason)``.  ``found=True`` means the exact fact is
    present; ``found=False`` carries ``REASON_PERSON_ABSENT`` (the fact's
    identity key is gone from the replay -- a *stale* loss),
    ``REASON_FACT_MISSING`` (the person is present but this fact value is
    not), or ``REASON_NOT_EVALUABLE`` (a partial-name key that cannot be
    identity-matched, D-08 -- never a red).

    ``fact_export`` is the export the *fact* was resolved from -- the
    fresh export when the fact was matched by stable_key, the original
    export when it fell back to the fact_id lookup -- so its
    ``person_keys`` map resolves the fact's owner ids to identity keys
    (a fact_id shift cannot silently mis-resolve a person)."""
    kind = fact.kind
    if kind == "person":
        field = fact.entry.get("field")
        value = fact.entry.get("value")
        key = fact_export.person_keys.get(fact.owner.get("id"))
        if key is None or not key.is_matchable:
            return False, REASON_NOT_EVALUABLE
        if key not in fresh.person_keys:
            return False, REASON_PERSON_ABSENT
        if (key, field, value) in fresh.person_facts:
            return True, None
        return False, REASON_FACT_MISSING
    if kind == "relationship":
        key_a = fact_export.person_keys.get(fact.owner.get("person_a"))
        key_b = fact_export.person_keys.get(fact.owner.get("person_b"))
        if (
            key_a is None or key_b is None
            or not key_a.is_matchable or not key_b.is_matchable
        ):
            return False, REASON_NOT_EVALUABLE
        if key_a not in fresh.person_keys or key_b not in fresh.person_keys:
            return False, REASON_PERSON_ABSENT
        rel_type = fact.owner.get("type")
        if rel_type == "parent-child":
            present = (key_a, key_b) in fresh.parent_child_pairs
        else:
            present = (rel_type, frozenset((key_a, key_b))) in fresh.symmetric_pairs
        return (True, None) if present else (False, REASON_FACT_MISSING)
    if kind == "marriage":
        field = fact.entry.get("field")
        value = fact.entry.get("value")
        key_a = fact_export.person_keys.get(fact.owner.get("person_a"))
        key_b = fact_export.person_keys.get(fact.owner.get("person_b"))
        if (
            key_a is None or key_b is None
            or not key_a.is_matchable or not key_b.is_matchable
        ):
            return False, REASON_NOT_EVALUABLE
        if key_a not in fresh.person_keys or key_b not in fresh.person_keys:
            return False, REASON_PERSON_ABSENT
        pair = _sorted_key_pair(key_a, key_b)
        if (pair, field, value) in fresh.marriage_facts:
            return True, None
        return False, REASON_FACT_MISSING
    # kind == "warning" never reaches here (handled in evaluate_gate).
    return False, REASON_NOT_EVALUABLE


def _classify_recall(orig_export, fresh: ExportFacts, rec: dict) -> tuple[str, str | None]:
    """One live recall report (verdict ``missing``) against the replayed
    export.  Returns ``(outcome, reason)`` where outcome is one of
    ``found`` / ``open-work`` / ``failed``.  The current-iteration gate
    never reds on any of them -- it reports progress only.

    - person-kind: found when a replayed person carries the recalled
      (given, surname) identity key; partial name (D-08) is failed.
    - fact-kind: found when a replayed person with the owner's identity
      key carries exactly (field, value); still missing is open-work; an
      unknown owner or partial-name owner is failed."""
    recall_kind = rec.get("recall_kind")
    if recall_kind == "person":
        given = rec.get("given")
        surname = rec.get("surname")
        if not (
            isinstance(given, str) and isinstance(surname, str)
            and given.strip() and surname.strip()
        ):
            return "failed", "malformed-name"
        key = person_identity_key(given, surname, orig_export.variant_table)
        if not key.is_matchable:
            return "failed", "partial-name"
        if key in fresh.person_keys:
            return "found", None
        return "open-work", "still-absent"
    if recall_kind == "fact":
        person_id = rec.get("person_id")
        field = rec.get("field")
        value = rec.get("value")
        if (
            not (isinstance(person_id, str) and person_id)
            or field not in RECALL_FACT_FIELDS
            or not (isinstance(value, str) and value)
        ):
            return "failed", "malformed"
        key = orig_export.person_keys.get(person_id)
        if key is None or not key.is_matchable:
            return "failed", "unknown-person"
        if (key, field, value) in fresh.person_facts:
            return "found", None
        return "open-work", "still-missing"
    return "failed", "unknown-recall-kind"


def census_stable_key_ambiguity(export) -> tuple[dict, dict]:
    """Build the ``stable_key -> fact`` map and census where it is ambiguous.

    ``review_verdicts.stable_key_for_fact`` keys a fact on its owner's
    display name (for a relationship, the sorted name pair) plus the field
    and value.  It carries no birth data, no stable person id and no
    parentage, so two facts about two *different* same-named pairs compute
    the same key -- the graph splits such people deliberately (INV-02 keeps
    them apart on parent columns), and the key cannot tell them apart.

    The map keeps **last-write-wins**, exactly as before, because refusing to
    resolve a colliding key would turn facts the gate currently finds into
    ``correct_lost`` and red the floor gate on an ambiguity nobody has been
    shown yet.  What changes is only that the ambiguity is now counted and
    reported, so a ``incorrect_reported`` movement can be checked against it
    (docs/open_tasks.md section 120; section 118.3's "five facts share one
    stable key" is this shape).

    Returns ``(by_stable_key, census)`` where census is counts-only::

        {"ambiguous_keys", "ambiguous_facts", "details"}

    ``details`` holds one ``{"kind", "field", "facts"}`` record per colliding
    key, sorted for deterministic output.  Never a name, a value or the key
    itself -- the key embeds the owners' display names (INV-05).
    """
    grouped: dict[str, list] = {}
    for fact in export.facts_by_id.values():
        key = stable_key_for_fact(fact)
        if key:
            grouped.setdefault(key, []).append(fact)

    by_stable_key = {key: facts[-1] for key, facts in grouped.items()}

    details = []
    for _key, facts in grouped.items():
        if len(facts) < 2:
            continue
        head = facts[0]
        entry = _attr_or_key(head, "entry") or {}
        kind = _attr_or_key(head, "kind")
        field_name = entry.get("field") or entry.get("type") or ""
        details.append({
            "kind": kind if isinstance(kind, str) else "",
            "field": field_name if isinstance(field_name, str) else "",
            "facts": len(facts),
        })
    details.sort(key=lambda r: (r["kind"], r["field"], -r["facts"]))

    census = {
        "ambiguous_keys": len(details),
        "ambiguous_facts": sum(r["facts"] for r in details),
        "details": details,
    }
    return by_stable_key, census


def evaluate_gate(
    orig_export,
    fresh_export,
    resolved: dict[str, dict],
    recalls: dict[str, dict],
) -> GateResult:
    """Classify every live verdict against the replayed export.

    ``resolved`` is ``VerdictStore.resolved()`` (polarity verdicts:
    correct / incorrect); ``recalls`` is ``VerdictStore.recalls()``
    (verdict ``missing``).  The fact kind comes from the original index,
    never the verdict record's free-form ``fact_kind`` (the same rule
    review_harness states).  Correct-marked person/relationship/marriage
    facts are the floor gate; warning-kind verdicts and incorrect-marked
    facts are reported, never required; recalls ride the soft
    current-iteration gate.

    Fact resolution now prefers the cross-cycle ``stable_key`` (R082): a
    migrated verdict record carries ``stable_key`` and is looked up against
    a stable_key-indexed map built from the fresh export, so a fact_id
    shift (R083 sibling/spouse derivation) no longer breaks matching.  An
    un-migrated record (no ``stable_key``) falls back to the original
    fact_id lookup against ``orig_export``; either way the fact is resolved
    against the export it actually came from, so ``_fact_is_found`` reads
    the right ``person_keys`` map.  The fact_id fallback is refused when
    the record's non-empty ``stable_key`` disagrees with the key that id
    computes now (a later crawl recycled the id): the record is counted
    as an unknown fact instead of judging a different fact."""
    fresh_facts = build_export_facts(fresh_export)
    # stable_key -> FactEntry over the fresh export, so a verdict recorded
    # against a shifted fact_id still resolves to the same content. The census
    # records where that map is ambiguous without changing it (section 120).
    fresh_by_stable_key, ambiguity = census_stable_key_ambiguity(fresh_export)

    result = GateResult()
    result.ambiguous_keys = ambiguity["ambiguous_keys"]
    result.ambiguous_facts = ambiguity["ambiguous_facts"]
    result.ambiguities = ambiguity["details"]
    for fact_id, rec in sorted(resolved.items()):
        verdict = rec.get("verdict")
        if verdict not in ("correct", "incorrect"):
            # Store drift the real VerdictStore API cannot produce (a
            # hand-edited sidecar): skipped loudly, never misreported as a
            # correct fact (the review_harness precedent).
            print(
                f"verdict_ground_truth_gate: skipping verdict {verdict!r} for "
                f"{fact_id} (unknown polarity)",
                file=sys.stderr,
            )
            continue
        # Resolve the fact the verdict names: stable_key first (migrated
        # record, fact_id-shift-proof), fact_id fallback (un-migrated).
        fact = None
        fact_export = orig_export
        stable_key = rec.get("stable_key")
        if stable_key:
            fact = fresh_by_stable_key.get(stable_key)
            if fact is not None:
                fact_export = fresh_export
        if fact is None:
            # Fact-id fallback.  When the record carries a stable_key and
            # the id still names a fact whose content computes a
            # different key, a later crawl recycled the id: the record
            # judges different content, so applying it here would attach
            # an old judgment to a different person.  Refuse it as an
            # unknown fact (INV-03 shape: the verdict is refused, the
            # fact and the person are untouched).  A keyless record or an
            # unknown-kind fact (empty computed key) keeps the fallback.
            fallback = orig_export.facts_by_id.get(fact_id)
            if fallback is not None and stable_key:
                computed = stable_key_for_fact(fallback)
                if computed and computed != stable_key:
                    fallback = None
            fact = fallback
            fact_export = orig_export
        if fact is None:
            result.unknown_facts += 1
            continue
        if fact.kind == "warning":
            if verdict == "correct":
                result.warnings_correct += 1
            else:
                result.warnings_incorrect += 1
            continue
        if verdict == "incorrect":
            result.incorrect_reported += 1
            result.incorrects.append(
                {
                    "fact_id": fact_id,
                    "kind": fact.kind,
                    "field": _loss_field_label(fact),
                }
            )
            continue
        # correct-marked fact: the floor gate.
        result.correct_total += 1
        found, reason = _fact_is_found(fact_export, fresh_facts, fact)
        if found:
            result.correct_found += 1
        elif reason == REASON_NOT_EVALUABLE:
            result.correct_not_evaluable += 1
        else:
            result.correct_lost += 1
            result.losses.append(
                {
                    "fact_id": fact_id,
                    "kind": fact.kind,
                    "reason": reason,
                    "field": _loss_field_label(fact),
                }
            )
    for fact_id, rec in sorted(recalls.items()):
        result.recalls_total += 1
        outcome, reason = _classify_recall(orig_export, fresh_facts, rec)
        if outcome == "found":
            result.recalls_found += 1
        elif outcome == "open-work":
            result.recalls_open_work += 1
        else:
            result.recalls_failed += 1
        result.recall_details.append(
            {"fact_id": fact_id, "outcome": outcome, "reason": reason}
        )
    return result


# ----------------------------------------------------------------------
# Loading
# ----------------------------------------------------------------------


def load_gate_inputs(orig_index_path: Path | str, fresh_index_path: Path | str):
    """Load the original export, the replayed export, and the base-scoped
    verdict sidecar (read-only).  Returns
    ``(orig_export, fresh_export, resolved, recalls)``."""
    orig_export = load_review_export(orig_index_path)
    fresh_export = load_review_export(fresh_index_path)
    store = VerdictStore.for_index(Path(orig_index_path))
    return orig_export, fresh_export, store.resolved(), store.recalls()


# ----------------------------------------------------------------------
# Report rendering
# ----------------------------------------------------------------------


def _fact_label(orig_export: ReviewExport, fact) -> dict[str, object]:
    """A name-bearing human label for a lost fact (report JSON only)."""
    kind = fact.kind
    if kind == "person":
        owner = fact.owner
        return {
            "owner_given": owner.get("primary_given"),
            "owner_surname": owner.get("primary_surname"),
            "field": fact.entry.get("field"),
            "value": fact.entry.get("value"),
        }
    if kind == "relationship":
        owner = fact.owner
        return {
            "type": owner.get("type"),
            "person_a_name": owner.get("person_a_name"),
            "person_b_name": owner.get("person_b_name"),
        }
    # marriage
    owner = fact.owner
    return {
        "person_a_name": owner.get("person_a_name"),
        "person_b_name": owner.get("person_b_name"),
        "field": fact.entry.get("field"),
        "value": fact.entry.get("value"),
    }


def _report_fact_label(orig_export: ReviewExport, fact_id: str) -> dict[str, object]:
    """The name-bearing label for a gate-resolved fact, keyed by the
    verdict's ``fact_id``.

    A migrated verdict whose ``fact_id`` has shifted off the original export
    is resolved by ``stable_key`` against the fresh export, so the id is not
    in ``orig_export.facts_by_id``.  The label degrades to the id-only
    identity (plus the resolution route) rather than crashing the report --
    the name-free record already carries the fact's kind/field for auditing.
    """
    fact = orig_export.facts_by_id.get(fact_id)
    if fact is None:
        return {"fact_id": fact_id, "resolved_via": "stable_key"}
    return _fact_label(orig_export, fact)


def format_report_json(
    result: GateResult,
    orig_export,
    *,
    generated_at: str,
    fresh_index: str,
    fresh_live_requests: int,
) -> str:
    """A schema_version 1 machine-readable report, name-bearing: it
    carries fact ids and display names for the operator, and lives only
    in the gitignored output dir (INV-05).  stdout stays name-free."""
    payload = {
        "schema_version": GATE_SCHEMA_VERSION,
        "generated_at": generated_at,
        "fresh_index": fresh_index,
        "fresh_live_request_lines": fresh_live_requests,
        # One source of truth: the report's counts are the programmatic
        # GateResult.as_counts() dict, so the CLI report and the golden
        # baseline cannot drift (INV-05: name-free either way).
        "counts": result.as_counts(),
        # Deliberately OUTSIDE "counts": that dict is pinned against the
        # golden baseline and must not grow (the write_run_summary
        # precedent). Counts and kinds only (section 120).
        "stable_key_ambiguity": {
            "ambiguous_keys": result.ambiguous_keys,
            "ambiguous_facts": result.ambiguous_facts,
            "details": result.ambiguities,
        },
        "losses": [
            {**loss, "fact": _report_fact_label(orig_export, loss["fact_id"])}
            for loss in result.losses
        ],
        "incorrects": [
            {**inc, "fact": _report_fact_label(orig_export, inc["fact_id"])}
            for inc in result.incorrects
        ],
        "recalls": result.recall_details,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)


def _per_kind_breakdown(result: GateResult) -> str:
    """A name-free per-kind breakdown of the floor-gate losses."""
    by_kind: dict[str, dict[str, int]] = {}
    for loss in result.losses:
        kind = loss["kind"]
        reason = loss["reason"]
        slot = by_kind.setdefault(kind, {"person-absent": 0, "fact-missing": 0})
        slot[reason] += 1
    parts = []
    for kind in sorted(by_kind):
        parts.append(
            f"{kind}={by_kind[kind]['person-absent']} person-absent, "
            f"{by_kind[kind]['fact-missing']} fact-missing"
        )
    return "; ".join(parts) if parts else "none"


def format_lost_field_breakdown(result: GateResult) -> str:
    """The name-free ``fields=...`` breakdown of the floor-gate losses.

    Labels come from ``GateResult.losses[*]['field']`` (person/marriage
    field name, or ``relationship/<type>``), so the line names the fixture
    shape that lost which field without naming a person or a value
    (INV-05).  ``none`` means the floor is green."""
    counts: dict[str, int] = {}
    for loss in result.losses:
        label = str(loss.get("field") or loss.get("kind") or "unknown")
        counts[label] = counts.get(label, 0) + 1
    if not counts:
        return "none"
    return ", ".join(f"{label}={counts[label]}" for label in sorted(counts))


def format_ambiguity_breakdown(result: GateResult) -> str:
    """``kind/field=keys`` for each ambiguous stable-key shape, sorted.

    Name-free: the fact kind and the field/edge-type label only, never the
    key, an owner name or a value."""
    if not result.ambiguities:
        return "none"
    counts: dict[str, int] = {}
    for record in result.ambiguities:
        label = f"{record.get('kind') or '?'}/{record.get('field') or '?'}"
        counts[label] = counts.get(label, 0) + 1
    return ", ".join(f"{label}={counts[label]}" for label in sorted(counts))


def format_report_text(result: GateResult) -> str:
    """The name-free console summary -- the lines recorded in
    docs/open_tasks.md (INV-05)."""
    lines = [
        "verdict-ground-truth gate: "
        f"correct-found={result.correct_found} "
        f"correct-lost={result.correct_lost} "
        f"incorrect-reported={result.incorrect_reported}",
        "verdict-ground-truth gate: "
        f"recalls-found={result.recalls_found} "
        f"recalls-open-work={result.recalls_open_work} "
        f"recalls-failed={result.recalls_failed}",
    ]
    if result.correct_not_evaluable:
        lines.append(
            f"verdict-ground-truth gate: correct-not-evaluable={result.correct_not_evaluable} "
            "(partial-name facts, D-08 -- reported, not required)"
        )
    if result.ambiguous_keys:
        # Only when there is ambiguity, so a clean corpus prints the same
        # lines it always did. Counts and kinds only -- the key itself embeds
        # the owners' display names (INV-05).
        lines.append(
            "verdict-ground-truth gate: "
            f"ambiguous-stable-keys={result.ambiguous_keys} "
            f"ambiguous-facts={result.ambiguous_facts} "
            f"kinds={format_ambiguity_breakdown(result)} "
            "(one key names several facts -- resolution is export-order "
            "dependent; reported, not acted on)"
        )
    if result.warnings_correct or result.warnings_incorrect:
        lines.append(
            "verdict-ground-truth gate: "
            f"warning-verdicts correct={result.warnings_correct} "
            f"incorrect={result.warnings_incorrect} "
            "(MEM126 own semantics, outside the fact floor)"
        )
    if result.unknown_facts:
        lines.append(
            f"verdict-ground-truth gate: unknown-facts={result.unknown_facts} "
            "(verdicts for fact ids this export lacks -- sidecar drift)"
        )
    if result.correct_lost:
        lines.append(
            f"verdict-ground-truth gate: FLOOR GATE FAILED -- loss breakdown: "
            f"{_per_kind_breakdown(result)}"
        )
    return "\n".join(lines)


# ----------------------------------------------------------------------
# Tracked synthetic corpus (worktree / fresh-clone floor gate)
# ----------------------------------------------------------------------

#: The manifest a tracked corpus directory carries.  It names a name-free
#: corpus id and the two export files, so the synthetic driver needs no
#: operator corpus discovery, no warm cache and no crawl.
TRACKED_CORPUS_MANIFEST = "corpus.json"
TRACKED_CORPUS_SCHEMA_VERSION = 1


def _sibling_name(value, *, manifest_path: Path, key: str) -> Path:
    """One manifest-referenced file, resolved under the corpus directory.

    The value must be a bare sibling filename (the same rule review_harness
    applies to ``documents_dir``): a tracked corpus is a self-contained
    directory, so an absolute path or one that climbs out is a malformed
    manifest, refused loudly rather than read from an arbitrary checkout."""
    if (
        not isinstance(value, str)
        or not value
        or value in (".", "..")
        or Path(value).name != value
    ):
        raise ValueError(
            f"{manifest_path}: '{key}' must be a bare sibling filename "
            f"(got {value!r})"
        )
    return manifest_path.parent / value


def load_tracked_corpus(corpus_dir: Path | str) -> tuple[str, Path, Path]:
    """Read a tracked corpus manifest and return
    ``(corpus_id, original_index_path, replayed_index_path)``.

    ``corpus_dir`` holds ``corpus.json`` plus the two export files.  The
    corpus id is name-free by contract (a plain fixture label; it is what
    the gate line prints), and both file references must be bare siblings
    of the manifest.  Malformed or missing state raises ``ValueError`` /
    ``OSError`` loudly -- a corpus this driver cannot read must never
    report a green gate."""
    manifest_path = Path(corpus_dir) / TRACKED_CORPUS_MANIFEST
    raw = manifest_path.read_text(encoding="utf-8")  # missing: loud OSError
    try:
        manifest = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{manifest_path}: corrupt corpus manifest JSON ({exc})") from exc
    if not isinstance(manifest, dict):
        raise ValueError(f"{manifest_path}: corpus manifest is not a JSON object")
    if manifest.get("schema_version") != TRACKED_CORPUS_SCHEMA_VERSION:
        raise ValueError(
            f"{manifest_path}: unsupported schema_version "
            f"{manifest.get('schema_version')!r} (expected "
            f"{TRACKED_CORPUS_SCHEMA_VERSION})"
        )
    corpus_id = manifest.get("corpus_id")
    if not isinstance(corpus_id, str) or not corpus_id.strip():
        raise ValueError(f"{manifest_path}: the manifest has no non-empty 'corpus_id'")
    original = _sibling_name(
        manifest.get("original_index"), manifest_path=manifest_path, key="original_index"
    )
    replayed = _sibling_name(
        manifest.get("replayed_index"), manifest_path=manifest_path, key="replayed_index"
    )
    return corpus_id, original, replayed


def evaluate_tracked_corpus(original_index: Path | str, replayed_index: Path | str) -> GateResult:
    """Evaluate one tracked corpus through the PRODUCTION gate path.

    ``load_gate_inputs`` reads the original export, the tracked replayed
    export and the original's verdicts sidecar; ``evaluate_gate`` does the
    classification (stable_key tier, then fact_id fallback).  No replay is
    driven: the tracked replayed index IS the replay shape, so this runs in
    a fresh clone with no warm cache and no operator corpus.  Both the
    real-corpus path (``run_and_evaluate``) and this one call the same
    ``evaluate_gate`` -- the comparison is never re-implemented here."""
    orig_export, fresh_export, resolved, recalls = load_gate_inputs(
        original_index, replayed_index
    )
    return evaluate_gate(orig_export, fresh_export, resolved, recalls)


def run_tracked_corpus_gate(corpus_dir: Path | str) -> tuple[str, GateResult]:
    """Load a tracked corpus manifest and evaluate it; return
    ``(corpus_id, GateResult)``.  No operator state is read."""
    corpus_id, original, replayed = load_tracked_corpus(corpus_dir)
    return corpus_id, evaluate_tracked_corpus(original, replayed)


def format_tracked_corpus_text(corpus_id: str, result: GateResult) -> str:
    """The one name-free line a tracked-corpus run prints (INV-05):
    corpus id, correct_total / found / lost, and the field breakdown of
    any lost fact.  A test drives this line and pins that no fixture name
    or value leaks into it."""
    return (
        f"ground-truth corpus {corpus_id}: "
        f"correct_total={result.correct_total} "
        f"found={result.correct_found} "
        f"lost={result.correct_lost} "
        f"fields={format_lost_field_breakdown(result)}"
    )


# ----------------------------------------------------------------------
# Replay driving
# ----------------------------------------------------------------------


def _count_live_request_lines(log_path: Path) -> tuple[int, list[str]]:
    """Live request lines are the engine's own 'GET  #N url'/'POST #N url'
    debug lines; cache hits log '(cached)' instead (the same scan
    reexport_cache_only.py performs -- restated here so the gate asserts
    zero live requests independently of the runner)."""
    live_pattern = re.compile(r"(?:GET|POST) +#\d+ +https?://\S+")
    hits = 0
    samples: list[str] = []
    with open(log_path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            if live_pattern.search(line):
                hits += 1
                if len(samples) < 5:
                    samples.append(line.strip())
    return hits, samples


def _newest_search_log(output_dir: Path) -> Path:
    logs = sorted(output_dir.glob("search_log_*.txt"), key=lambda p: p.stat().st_mtime)
    if not logs:
        raise SystemExit(f"no search log written under {output_dir} -- the replay did not run?")
    return logs[-1]


def run_replay(args: argparse.Namespace) -> tuple[Path, int]:
    """Run the cache-only replay into the tmp output dir; return the fresh
    index path and the live-request-line count from the run's own log.

    The sidecar is copied into the tmp dir first so the replay's recall
    seeding (D076) picks up the same live recalls the gate then checks --
    without it the seeded subjects would be absent and every person-kind
    recall would falsely read open-work.  The copy is read-only on the
    original and lands only in the gitignored tmp dir.

    The previous export's index and documents store are seeded into the tmp
    dir as well, for the same reason: S02 held-text recovery and S03's
    presence-avoidant seed gate both call ``presence.load_previous_export``
    against ``<output_dir>/<base>_review.json`` (plus its documents store,
    which ``review_harness.load_review_export`` hard-requires).  Without
    them the replay degrades to cold-run behavior -- it re-seeds every
    person-kind recall the warming run suppressed, its crawl scope diverges
    (more subjects -> more people -> more requests), and the warm cache can
    never cover it (the gate-replay divergence, MEM351).  Both copies are
    read-only on the originals and land only in the gitignored tmp dir."""
    base_name = export_base_name(args.given, args.surname)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    sidecar = store_path_for_index(Path(args.index))
    seed_sidecar = output_dir / f"{base_name}_review_verdicts.jsonl"
    if sidecar.exists():
        shutil.copyfile(sidecar, seed_sidecar)
    elif seed_sidecar.exists():
        seed_sidecar.unlink()

    # Seed the previous export's index and documents store so S02/S03 read
    # the same previous-export state the warming run saw.  The documents dir
    # is named by the index's own ``documents_dir`` field (a bare sibling
    # name), so copy it verbatim.  A missing index here is a cold run and the
    # replay degrades exactly as it did before this fix.
    if Path(args.index).exists():
        shutil.copyfile(args.index, output_dir / f"{base_name}_review.json")
        try:
            _idx = json.loads(Path(args.index).read_text(encoding="utf-8"))
            documents_dir_name = _idx.get("documents_dir")
        except (OSError, ValueError, json.JSONDecodeError):
            documents_dir_name = None
        if documents_dir_name:
            src_docs = Path(args.index).parent / documents_dir_name
            if src_docs.is_dir():
                shutil.copytree(
                    src_docs, output_dir / documents_dir_name, dirs_exist_ok=True
                )

    script = _REPO_ROOT / "scripts" / "reexport_cache_only.py"
    cmd = [
        sys.executable, str(script),
        "--given", args.given,
        "--surname", args.surname,
        "--contact", args.contact,
        "--max-tree-search-depth", str(args.max_tree_search_depth),
        "--max-generations", str(args.max_generations),
        "--max-requests", str(args.max_requests),
        "--on-miss", args.on_miss,
        "--output-dir", args.output_dir,
        "--cache-dir", args.cache_dir,
    ]
    if args.no_alternate_surname_search:
        cmd.append("--no-alternate-surname-search")
    if args.no_derive_child_search_subjects:
        cmd.append("--no-derive-child-search-subjects")
    if args.no_blood_eligibility_gate:
        cmd.append("--no-blood-eligibility-gate")
    completed = subprocess.run(cmd, capture_output=True, text=True)
    if completed.returncode != 0:
        print(
            "verdict-ground-truth gate: replay failed (exit "
            f"{completed.returncode}); the warm cache does not cover the replay "
            "or the replay aborted on a cache miss -- no live request was issued.",
            file=sys.stderr,
        )
        if completed.stdout.strip():
            print(completed.stdout.strip(), file=sys.stderr)
        if completed.stderr.strip():
            print(completed.stderr.strip(), file=sys.stderr)
        raise SystemExit(2)

    log_path = _newest_search_log(output_dir)
    live, samples = _count_live_request_lines(log_path)
    if live != 0:
        print(
            f"verdict-ground-truth gate: replay log {log_path.name} records "
            f"{live} live request line(s) -- the gate refuses a replay that "
            "issued a live request.", file=sys.stderr,
        )
        for sample in samples:
            print(f"verdict-ground-truth gate: LIVE LINE {sample}", file=sys.stderr)
        raise SystemExit(2)

    fresh_index = output_dir / f"{base_name}_review.json"
    if not fresh_index.exists():
        print(
            f"verdict-ground-truth gate: the replay wrote no {fresh_index.name} "
            f"under {output_dir}.", file=sys.stderr,
        )
        raise SystemExit(2)
    return fresh_index, live


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Build and parse the gate's CLI arguments (extracted from ``main`` so
    the real-corpus test can drive ``run_and_evaluate`` programmatically
    with the same flag surface the CLI exposes)."""
    parser = argparse.ArgumentParser(
        description="Replay the current algorithm from the warm cache and gate the "
                    "reviewer's verdicts against it (no live requests).  Or evaluate "
                    "a tracked synthetic corpus with no cache at all "
                    "(--tracked-corpus).")
    parser.add_argument("--index",
                        help="Path to the original <base>_review.json (the base-scoped "
                             "verdicts sidecar is its sibling)")
    parser.add_argument("--given")
    parser.add_argument("--surname")
    parser.add_argument("--contact",
                        help="User-Agent contact string (never stored by this script)")
    parser.add_argument("--output-dir",
                        help="tmp dir for the replayed export (gitignored; the sidecar "
                             "seed and the report JSON land here)")
    parser.add_argument("--tracked-corpus", default=None,
                        help="Directory holding corpus.json + a tracked original and "
                             "replayed review index (tests/fixtures/ground_truth/<corpus>). "
                             "Runs the same evaluation path with no cache, no crawl and "
                             "no operator corpus; mutually exclusive with the replay flags.")
    parser.add_argument("--cache-dir", default=".odessa_cache")
    parser.add_argument("--max-tree-search-depth", type=int, default=2)
    parser.add_argument("--max-generations", type=int, default=5)
    parser.add_argument("--max-requests", type=int, default=5000)
    parser.add_argument("--on-miss", choices=["abort", "empty404"], default="abort",
                        help="abort: fail loudly on the first cache miss (the honest "
                             "choice); empty404: complete degraded (never presented as clean)")
    parser.add_argument("--no-alternate-surname-search", action="store_true",
                        help="Replay with the M088/S01 alternate-surname search OFF "
                             "(the crawl's rollback). A cache warmed by the "
                             "pre-M088 crawl shape must use this to stay a "
                             "zero-request replay.")
    parser.add_argument("--no-derive-child-search-subjects", action="store_true",
                        help="Replay with the M085/S02 surname-less child "
                             "terminal-subject derivation OFF (the crawl's "
                             "rollback). A cache warmed by the pre-M085 crawl "
                             "shape must use this alongside "
                             "--no-alternate-surname-search to stay a "
                             "zero-request replay.")
    parser.add_argument("--no-blood-eligibility-gate", action="store_true",
                        help="Replay with the M093/S02 blood-affinal traversal "
                             "gate OFF (the crawl's rollback). A cache warmed "
                             "by the pre-M093 crawl shape must use this "
                             "alongside the other two rollbacks to stay a "
                             "zero-request replay.")
    parser.add_argument("--report", default=None,
                        help="Path for the gate report JSON (defaults to "
                             "<output-dir>/<base>_gate_report.json)")
    args = parser.parse_args(argv)
    if args.tracked_corpus:
        replay_only = [
            flag for flag in ("index", "given", "surname", "contact", "output_dir")
            if getattr(args, flag)
        ]
        if replay_only:
            parser.error(
                "--tracked-corpus cannot be combined with the replay flags: "
                + ", ".join("--" + flag.replace("_", "-") for flag in replay_only)
            )
    else:
        for flag in ("index", "given", "surname", "contact", "output_dir"):
            if not getattr(args, flag):
                parser.error(
                    "the following arguments are required: --"
                    + flag.replace("_", "-")
                )
    return args


def run_and_evaluate(args: argparse.Namespace) -> GateResult:
    """The programmatic path: drive the cache-only replay, load the gate
    inputs, and evaluate -- returning the raw ``GateResult`` without the
    console report or report JSON that ``main`` layers on top.  The
    real-corpus test calls this (via ``parse_args``) so it can pin
    ``as_counts()`` directly.

    ``main`` keeps its own replay/load/evaluate/report flow intact so
    ``orig_export`` stays in scope for ``format_report_json`` (the
    name-bearing report); this helper intentionally does not return it."""
    fresh_index, _live = run_replay(args)
    orig_export, fresh_export, resolved, recalls = load_gate_inputs(
        args.index, fresh_index
    )
    return evaluate_gate(orig_export, fresh_export, resolved, recalls)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    if args.tracked_corpus:
        try:
            corpus_id, result = run_tracked_corpus_gate(args.tracked_corpus)
        except (OSError, ValueError) as exc:
            print(f"verdict-ground-truth gate: error: {exc}", file=sys.stderr)
            return 2
        print(format_tracked_corpus_text(corpus_id, result))
        return 0 if result.floor_green else 1

    try:
        fresh_index, live = run_replay(args)
    except SystemExit:
        raise
    except (OSError, ValueError) as exc:
        print(f"verdict-ground-truth gate: error: {exc}", file=sys.stderr)
        return 2

    try:
        orig_export, fresh_export, resolved, recalls = load_gate_inputs(
            args.index, fresh_index
        )
    except (OSError, ValueError) as exc:
        print(f"verdict-ground-truth gate: error: {exc}", file=sys.stderr)
        return 2

    result = evaluate_gate(orig_export, fresh_export, resolved, recalls)

    report_path = Path(args.report) if args.report else (
        Path(args.output_dir) / f"{export_base_name(args.given, args.surname)}_gate_report.json"
    )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    from datetime import datetime, timezone
    report_path.write_text(
        format_report_json(
            result, orig_export,
            generated_at=datetime.now(timezone.utc).isoformat(),
            fresh_index=str(fresh_index),
            fresh_live_requests=live,
        ) + "\n",
        encoding="utf-8",
    )

    print(format_report_text(result))
    return 0 if result.floor_green else 1


if __name__ == "__main__":
    raise SystemExit(main())
